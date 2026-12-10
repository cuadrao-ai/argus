"""Register only the cleanup needed for saved personal source connections."""

from contextlib import ExitStack

from loguru import logger
from psycopg_pool import ConnectionPool

from argus.api.account_deletion_runtime import failure_reason
from argus.domain.ingestion.gmail.adapter import GmailAdapter
from argus.domain.ingestion.gmail.client import GmailClient
from argus.domain.ingestion.gmail.senders_postgres import PostgresSenderRepository
from argus.domain.ingestion.hub import IngestionHub
from argus.domain.ingestion.plaid import config
from argus.domain.ingestion.plaid.adapter import PlaidAdapter
from argus.domain.ingestion.plaid.client import PlaidClient
from argus.domain.ingestion.shortcuts.store import (
    PostgresDeviceTokenStore,
    ShortcutsAdapter,
)


def register_cleanup(
    hub: IngestionHub, *, pool: ConnectionPool | None = None
) -> ExitStack:
    with ExitStack() as clients:
        mail = GmailClient()
        clients.callback(mail.close)
        hub.register(
            GmailAdapter(
                mail, PostgresSenderRepository(pool) if pool is not None else None
            )
        )
        hub.register(
            ShortcutsAdapter(PostgresDeviceTokenStore(pool) if pool is not None else None)
        )
        try:
            bank = config.plaid_config_from_env()
        except ValueError as exc:
            logger.warning(
                "Bank grant revocation unavailable: {} {}",
                type(exc).__name__,
                failure_reason(exc),
            )
        else:
            if bank.configured:
                client = PlaidClient(bank)
                clients.callback(client.close)
                hub.register(PlaidAdapter(client))
        return clients.pop_all()
