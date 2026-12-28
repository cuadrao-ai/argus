import os
from datetime import datetime

import pytest
from argus.llm.openrouter_key_policy import (
    MODEL_CREDENTIAL_ENV_NAMES,
    RETIRED_MODEL_CREDENTIAL_ENV_NAMES,
)

PROVIDER_CREDENTIAL_ENV_VARS = (
    *MODEL_CREDENTIAL_ENV_NAMES,
    *RETIRED_MODEL_CREDENTIAL_ENV_NAMES,
    "PERPLEXITY_API_KEY",
    "CUADRAO_APPROVAL_EMAIL_SMTP_PASSWORD",
)


def _live_evals_requested() -> bool:
    return os.getenv("ARGUS_RUN_LIVE_EVALS") == "1"


@pytest.fixture
def signed_in(monkeypatch):
    """The sign-in check for API tests: ``signed_in.add(token, ...)`` signs a
    token in as that account."""
    from tests.signed_in_support import SignedInAccounts

    accounts = SignedInAccounts()
    monkeypatch.setattr("argus.api.dependencies.resolve_identity", accounts.resolve)
    return accounts


@pytest.fixture(autouse=True)
def mock_auth_env(monkeypatch):
    monkeypatch.setenv("APP_ENV", os.getenv("APP_ENV", "test"))
    monkeypatch.setenv("NEXT_PUBLIC_MOCK_AUTH", "true")
    monkeypatch.setenv("ARGUS_DEV_MEMORY_FALLBACK", "true")
    monkeypatch.setenv("ARGUS_CONTEXT_PACKETS_ENABLED", "false")


@pytest.fixture(autouse=True)
def reads_finish_inside_the_request(monkeypatch):
    """Tests that watch the app's real document puller override this by name."""
    from tests.document_reads_support import read_inside_each_dispatch

    read_inside_each_dispatch(monkeypatch)


@pytest.fixture
def freeze_new_york_clock(monkeypatch):
    """Freeze the one clock every "today" reads at an aware instant."""
    from argus.domain import clock as new_york_clock

    def freeze(at: datetime) -> None:
        assert at.tzinfo is not None, "freeze the clock at an aware instant"
        import sys

        receipt_stub = sys.modules.get("tests.business.receipt_stub")
        if receipt_stub is not None:
            receipt_stub.reset_receipt_clock()

        class _Frozen(datetime):
            @classmethod
            def now(cls, tz=None):  # type: ignore[override]
                return at.astimezone(tz) if tz is not None else at.replace(tzinfo=None)

        monkeypatch.setattr(new_york_clock, "datetime", _Frozen)

    return freeze


@pytest.fixture(autouse=True)
def reset_receipt_clock_each_test():
    import sys

    receipt_stub = sys.modules.get("tests.business.receipt_stub")
    if receipt_stub is not None:
        receipt_stub.reset_receipt_clock()
    yield
    receipt_stub = sys.modules.get("tests.business.receipt_stub")
    if receipt_stub is not None:
        receipt_stub.reset_receipt_clock()


@pytest.fixture(autouse=True)
def provider_free_env(monkeypatch):
    """Suite runs stay provider-free unless a live eval is explicitly requested.

    Sanctioned live runs own their credentials, including credentials supplied
    by `ARGUS_EVAL_ENV_FILE`. Credentials are emptied rather than deleted:
    `load_project_dotenv()`
    uses `override=False`, which refills an absent variable from a worktree
    `.env`.
    """
    if _live_evals_requested():
        return
    for name in PROVIDER_CREDENTIAL_ENV_VARS:
        monkeypatch.setenv(name, "")


@pytest.fixture(scope="session")
def storage_watch():
    """The watch of ``tests/owner_lock_storage.py``, in a real-Postgres run."""
    dsn = os.getenv("ARGUS_DISPOSABLE_DATABASE_URL", "").strip()
    if not dsn:
        yield None
        return
    from tests.owner_lock_storage import watching

    with watching(dsn) as watch:
        yield watch


@pytest.fixture(autouse=True)
def storage_outside_the_owner_locks(storage_watch):
    """Only a function ``tests/owner_lock_storage.py`` names holds an owner
    lock or an owner's stored-object lock while it calls storage."""
    if storage_watch is None:
        yield
        return
    seen = len(storage_watch.unnamed)
    yield
    unnamed = sorted(set(storage_watch.unnamed[seen:]))
    assert not unnamed, (
        "storage was called under a lock: move the call out of the lock, or name"
        " the function that holds it in tests/owner_lock_storage.py with its"
        f" reason: {unnamed}"
    )


@pytest.fixture
def settlement_on(monkeypatch):
    """Por cobrar and Por pagar on, for a flow that marks documents cobrado or pagado."""
    monkeypatch.setenv("CUADRAO_BUSINESS_SETTLEMENT_ENABLED", "true")


@pytest.fixture
def extra_countries_on(monkeypatch):
    """Every registry country offered, for a flow that starts a Business outside the Dominican Republic."""
    monkeypatch.setenv("CUADRAO_BUSINESS_EXTRA_COUNTRIES_ENABLED", "true")


@pytest.fixture
def typed_notes_on(monkeypatch):
    """Nota escrita on, for a flow that creates a draft by typing it."""
    monkeypatch.setenv("CUADRAO_BUSINESS_TYPED_NOTES_ENABLED", "true")


@pytest.fixture
def receipt_parts_on(monkeypatch):
    """Unificar on, for a flow that joins two files as one receipt."""
    monkeypatch.setenv("CUADRAO_BUSINESS_RECEIPT_PARTS_ENABLED", "true")


@pytest.fixture
def invitations_on(monkeypatch):
    """Business invitations on, for a flow that lists or accepts an invitation."""
    monkeypatch.setenv("CUADRAO_BUSINESS_INVITE_EMAIL_ENABLED", "true")
    monkeypatch.setenv("CUADRAO_BUSINESS_INVITE_ADMISSION_ENABLED", "true")
    monkeypatch.setenv("CUADRAO_APP_ORIGIN", "https://app.example.test")
