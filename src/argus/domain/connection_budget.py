"""Every database connection number the API and the document worker use.

The document listener always pins one session per worker. Reserve it for both
generations during a rolling deploy, in either pooler mode.

The hosted pooler lends at most ``POOLER_SERVER_CONNECTIONS`` server
connections and accepts at most ``POOLER_CLIENT_LIMIT`` client connections.
How many the app may open depends on the pooler mode ``DATABASE_URL`` names:

- Transaction mode (port 6543) lends a server connection for one transaction
  and takes it back at commit. One deploy generation's pools sum to what the
  session-mode tools (migrations, the production gate, the DGII import, an
  operator's psql) leave. While a deploy overlaps two generations, the pooler
  queues their transactions as the old one drains.
- Session mode (port 5432, and a direct connection) pins a server connection
  to each client, so both generations of a deploy fit at once.

Both stay correct, so changing the port, or changing it back, is the switch.
Transient signup connections are outside these pools.
"""

from __future__ import annotations

from dataclasses import dataclass

from psycopg.conninfo import conninfo_to_dict, make_conninfo

# Production pooler on Nano compute, from the Supabase dashboard (2026-12-03).
POOLER_SERVER_CONNECTIONS = 15
POOLER_CLIENT_LIMIT = 200
SESSION_MODE_RESERVE = 2
DEPLOY_GENERATIONS = 2
TRANSACTION_POOLER_PORT = 6543
SESSION_POOLER_PORT = 5432
DOCUMENT_LISTENER_CONNECTIONS = 1
DOCUMENT_LISTENER_NAME = "cuadrao-documents-listener"
DOCUMENT_LISTENER_CONNECT_TIMEOUT = 2

# A dropped idle connection fails fast instead of hanging.
KEEPALIVES = {
    "keepalives": 1,
    "keepalives_idle": 60,
    "keepalives_interval": 10,
    "keepalives_count": 3,
}


@dataclass(frozen=True)
class PoolBudget:
    name: str
    min_size: int
    max_size: int
    # Seconds a borrow waits for a free connection.
    timeout: float
    max_lifetime: float = 3_600.0
    max_idle: float = 600.0
    connect_timeout: int | None = None


@dataclass(frozen=True)
class GenerationBudget:
    """The SQL pools and reserved listener slots for a deploy generation."""

    server_connections: int
    business: PoolBudget
    # One short read per signed-in request.
    identity: PoolBudget
    listener_reserve: int

    @property
    def worker_connections(self) -> int:
        return (
            self.server_connections - self.business.max_size - self.identity.max_size
            - self.listener_reserve
        )

    def worker(self, max_reads: int) -> PoolBudget:
        """One connection per read in flight and one the pull and sweep threads
        share, never more than the worker's share."""

        return PoolBudget(
            "cuadrao-documents-worker",
            min_size=1,
            max_size=min(max_reads + 1, self.worker_connections),
            timeout=30.0,
        )

    def opened(self, max_reads: int) -> int:
        """Connections one generation can hold at once."""

        return (
            self.business.max_size + self.identity.max_size + self.worker(max_reads).max_size
            + DOCUMENT_LISTENER_CONNECTIONS
        )


def _generation(
    server_connections: int, *, business: int, identity: int, listener_reserve: int
) -> GenerationBudget:
    return GenerationBudget(
        server_connections,
        PoolBudget("cuadrao-business", min_size=2, max_size=business, timeout=30.0),
        PoolBudget(
            "cuadrao-identity", min_size=1, max_size=identity, timeout=2.0, connect_timeout=2
        ),
        listener_reserve,
    )


# One person's reload sends about six reads at once, and the email and fiscal
# loops borrow beside them. One identity connection made those reads queue for
# it in a local load run (#2675).
TRANSACTION = _generation(
    POOLER_SERVER_CONNECTIONS - SESSION_MODE_RESERVE,
    business=7, identity=2, listener_reserve=DEPLOY_GENERATIONS * DOCUMENT_LISTENER_CONNECTIONS,
)
SESSION = _generation(
    POOLER_SERVER_CONNECTIONS // DEPLOY_GENERATIONS,
    business=3, identity=1, listener_reserve=DOCUMENT_LISTENER_CONNECTIONS,
)
IDENTITY_STATEMENT_TIMEOUT_MS = 2_000


def budget_for(database_url: str) -> GenerationBudget:
    ports = set(str(conninfo_to_dict(database_url).get("port") or "").split(","))
    return TRANSACTION if ports == {str(TRANSACTION_POOLER_PORT)} else SESSION


def document_listener_url(database_url: str) -> str | None:
    """Pin a separate session on Supabase's session port, or use a direct URL.

    Unknown transaction poolers and mixed endpoints stay polling-only.
    """

    info = conninfo_to_dict(database_url)
    port = str(info.get("port") or SESSION_POOLER_PORT)
    host = str(info.get("host") or "")
    if not host or info.get("service") or "," in host or not port.isdecimal():
        return None
    if int(port) != TRANSACTION_POOLER_PORT:
        return make_conninfo(database_url, port=port)
    if not host.lower().endswith(".pooler.supabase.com"):
        return None
    return make_conninfo(database_url, port=SESSION_POOLER_PORT)
