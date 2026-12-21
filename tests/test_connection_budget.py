"""Every pool fits the pooler in the mode DATABASE_URL names, during a deploy too."""

import pytest
from argus.domain.connection_budget import (
    DEPLOY_GENERATIONS,
    DOCUMENT_LISTENER_CONNECTIONS,
    POOLER_CLIENT_LIMIT,
    POOLER_SERVER_CONNECTIONS,
    SESSION,
    SESSION_MODE_RESERVE,
    TRANSACTION,
    GenerationBudget,
    budget_for,
    document_listener_url,
)
from argus.domain.ingestion.documents.config import DocumentJobSettings

_LOWEST, _HIGHEST = DocumentJobSettings.model_fields["max_reads"].metadata
READ_CAPS = range(_LOWEST.ge, _HIGHEST.le + 1)
MODES = pytest.mark.parametrize(
    "mode", [TRANSACTION, SESSION], ids=["transaction", "session"]
)


@pytest.mark.parametrize(
    ("database_url", "mode"),
    [
        ("postgresql://postgres.ref:x@aws-1-us-east-2.pooler.supabase.com:6543/postgres", TRANSACTION),
        ("host=pooler.example.test port=6543 dbname=postgres", TRANSACTION),
        ("postgresql://postgres.ref:x@aws-1-us-east-2.pooler.supabase.com:5432/postgres", SESSION),
        ("postgresql://postgres:x@db.ref.supabase.co/postgres", SESSION),
        ("postgresql://postgres:x@one:6543,two:5432/postgres", SESSION),
    ],
)
def test_the_url_port_names_the_pooler_mode(
    database_url: str, mode: GenerationBudget
) -> None:
    assert budget_for(database_url) is mode


@pytest.mark.parametrize("max_reads", READ_CAPS)
def test_a_transaction_mode_generation_leaves_the_session_tools_their_share(
    max_reads: int,
) -> None:
    assert (
        TRANSACTION.opened(max_reads)
        + (DEPLOY_GENERATIONS - 1) * DOCUMENT_LISTENER_CONNECTIONS
        + SESSION_MODE_RESERVE
        <= POOLER_SERVER_CONNECTIONS
    )


@pytest.mark.parametrize("max_reads", READ_CAPS)
def test_two_session_mode_generations_fit_the_pooler_at_once(max_reads: int) -> None:
    assert DEPLOY_GENERATIONS * SESSION.opened(max_reads) <= POOLER_SERVER_CONNECTIONS


@MODES
@pytest.mark.parametrize("max_reads", READ_CAPS)
def test_two_generations_stay_under_the_client_limit(
    mode: GenerationBudget, max_reads: int
) -> None:
    assert (
        DEPLOY_GENERATIONS * mode.opened(max_reads) + SESSION_MODE_RESERVE
        <= POOLER_CLIENT_LIMIT
    )


@MODES
def test_the_worker_takes_what_the_api_leaves(mode: GenerationBudget) -> None:
    assert mode.worker_connections >= 2
    assert mode.opened(READ_CAPS[-1]) == (
        mode.server_connections - mode.listener_reserve + DOCUMENT_LISTENER_CONNECTIONS
    )


@MODES
@pytest.mark.parametrize("max_reads", READ_CAPS)
def test_the_worker_holds_a_connection_per_read_and_one_for_its_threads(
    mode: GenerationBudget, max_reads: int
) -> None:
    assert mode.worker(max_reads).max_size == min(
        max_reads + 1, mode.worker_connections
    )


@MODES
def test_every_pool_keeps_a_warm_connection(mode: GenerationBudget) -> None:
    for budget in (mode.business, mode.identity, mode.worker(READ_CAPS[0])):
        assert 1 <= budget.min_size <= budget.max_size
        assert budget.timeout > 0
        assert budget.max_idle < budget.max_lifetime


@pytest.mark.parametrize(
    ("given", "host", "port"),
    [
        ("postgresql://local@127.0.0.1:57082/postgres", "127.0.0.1", "57082"),
        ("postgresql://local@db.fake.supabase.co/postgres", "db.fake.supabase.co", "5432"),
        (
            "postgresql://local@aws-1-us-east-2.pooler.supabase.com:6543/postgres",
            "aws-1-us-east-2.pooler.supabase.com",
            "5432",
        ),
        (
            "postgresql://local@aws-1-us-east-2.pooler.supabase.com:5432/postgres",
            "aws-1-us-east-2.pooler.supabase.com",
            "5432",
        ),
    ],
)
def test_document_listener_uses_the_same_host_but_not_a_transaction_port(given, host, port):
    from psycopg.conninfo import conninfo_to_dict

    assert conninfo_to_dict(document_listener_url(given)) == {
        **conninfo_to_dict(given), "host": host, "port": port,
    }


@pytest.mark.parametrize("given", [
    "postgresql://local@unknown.example:6543/postgres",
    "postgresql://local@one:6543,two:5432/postgres",
    "service=unknown",
])
def test_worker_does_not_guess_an_unknown_listener_endpoint(given):
    assert document_listener_url(given) is None
