"""When Facturación is offered, and which fiscal service a process may reach."""

import os
import subprocess
import sys
import threading
from types import SimpleNamespace

import pytest
from argus.api import invoice_issuance
from argus.domain.business.invoicing import _provider_wire
from argus.domain.business.invoicing.config import (
    LIVE_ORIGIN,
    TEST_ORIGIN,
    TEST_STORAGE,
    ProviderAccess,
)
from argus.domain.business.invoicing.provider_client import FiscalProviderError
from loguru import logger
from pydantic import SecretStr

ORIGIN = "CUADRAO_FISCAL_PROVIDER_ORIGIN"
STORAGE = "CUADRAO_FISCAL_PROVIDER_ARTIFACT_HOST"
TOKEN = "CUADRAO_FISCAL_PROVIDER_TOKEN"
SECRET = "CUADRAO_FISCAL_CALLBACK_SECRET"
SMTP = "CUADRAO_INVOICE_LOCAL_SMTP_PORT"
LIVE_STORAGE = "originals.invalid"
TEST = {
    ORIGIN: TEST_ORIGIN,
    STORAGE: TEST_STORAGE,
    TOKEN: "synthetic-token",
    SECRET: "synthetic-secret",
}
LIVE = TEST | {ORIGIN: LIVE_ORIGIN, STORAGE: LIVE_STORAGE}
ELSEWHERE = ("", "development", "local", "test", "staging", " Staging ", "preview")


class Untouched:
    def __getattr__(self, name):
        raise AssertionError(f"the pool was used: {name}")


@pytest.fixture
def start(monkeypatch):
    untouched = Untouched()

    def start(settings, *, app_env="", enabled="true", pool=untouched, trial=None):
        for name in ("APP_ENV", "ARGUS_ENV", "ARGUS_APP_ENV", "ENVIRONMENT", *TEST, SMTP):
            monkeypatch.delenv(name, raising=False)
        named = {"APP_ENV": app_env, "CUADRAO_BUSINESS_INVOICING_ENABLED": enabled}
        for name, value in (named | settings).items():
            monkeypatch.setenv(name, value)
        state = SimpleNamespace(financial_accounts_pool=pool, fiscal_sandbox=trial)
        app = SimpleNamespace(state=state)
        invoice_issuance.start_issuance(app)
        return invoice_issuance.issue_service(SimpleNamespace(app=app))

    return start


@pytest.fixture
def resolved(monkeypatch):
    """The hosts that were looked up. Each one answers with a refused address."""
    hosts = []

    def lookup(host, *_, **__):
        hosts.append(host)
        return [(None, None, None, None, ("127.0.0.1", 443))]

    monkeypatch.setattr(_provider_wire.socket, "getaddrinfo", lookup)
    return hosts


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("app_env", "own", "other"),
    [
        *((name, TEST, LIVE) for name in ELSEWHERE),
        *((name, LIVE, TEST) for name in ("production", " Production ")),
    ],
)
async def test_a_process_reaches_only_the_service_of_its_environment(
    start, resolved, app_env, own, other
):
    service = start(own, app_env=app_env)
    with pytest.raises(FiscalProviderError, match="destination_denied"):
        await service.provider.find("COMPANY", "000000001", "E32", "E320000000001")
    assert resolved == [own[ORIGIN].split("/")[2]]
    for name in (ORIGIN, STORAGE):
        with pytest.raises(RuntimeError, match=name) as refusal:
            start(own | {name: other[name]}, app_env=app_env)
        assert other[name] not in str(refusal.value)
    with pytest.raises(RuntimeError, match=f"{ORIGIN}, {STORAGE}"):
        start(other, app_env=app_env)


@pytest.mark.parametrize("name", TEST)
@pytest.mark.parametrize(("app_env", "own"), [("staging", TEST), ("production", LIVE)])
def test_a_missing_setting_offers_nothing_and_says_which(start, app_env, own, name):
    lines = []
    sink = logger.add(lambda line: lines.append(str(line)), level="WARNING")
    try:
        assert start(own | {name: ""}, app_env=app_env) is None
    finally:
        logger.remove(sink)
    (line,) = lines
    assert name in line and not any(other in line for other in {*TEST} - {name})


def test_nothing_is_checked_or_used_while_the_switch_is_off(start):
    threads = threading.active_count()
    assert start(LIVE, enabled="false") is None
    assert start({}, enabled="false") is None
    assert threading.active_count() == threads


@pytest.mark.parametrize("storage", ["https://originals.invalid", "originals.invalid/x"])
def test_the_live_storage_is_a_plain_host_name(start, storage):
    with pytest.raises(RuntimeError, match=STORAGE):
        start(LIVE | {STORAGE: storage}, app_env="production")


@pytest.mark.parametrize("token", ["with space", "line\nbreak", "ñ", " "])
def test_a_token_that_cannot_be_a_header_is_refused_unread(start, token):
    with pytest.raises(RuntimeError, match=TOKEN) as refusal:
        start(TEST | {TOKEN: token})
    assert str(refusal.value).count(token.strip() or "\n") == 0


def test_what_else_stops_a_start(start):
    with pytest.raises(RuntimeError, match="invoice_adapter_conflict"):
        start(TEST, trial=object())
    with pytest.raises(RuntimeError, match="invoice_durable_store_required"):
        start(TEST, pool=None)
    assert start(TEST | {ORIGIN: TEST_ORIGIN + "/", SMTP: "2525"}, app_env="development")
    for app_env, own in (("staging", TEST), ("production", LIVE)):
        with pytest.raises(RuntimeError, match=SMTP):
            start(own | {SMTP: "2525"}, app_env=app_env)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("own", "other"),
    [
        ((TEST_ORIGIN, TEST_STORAGE), (LIVE_ORIGIN, LIVE_STORAGE)),
        ((LIVE_ORIGIN, LIVE_STORAGE), (TEST_ORIGIN, TEST_STORAGE)),
    ],
)
async def test_the_transport_opens_nothing_but_its_two_hosts(resolved, own, other):
    transport = _provider_wire.HttpsTransport(ProviderAccess(*own, SecretStr("fake")))
    refused = [
        (other[0] + "/invoices", True),
        (f"https://{other[1]}/users/a.xml", False),
        (own[0] + "/invoices", False),
        (f"https://{own[1]}/users/a.xml", True),
        (own[0] + ".invalid/invoices", True),
    ]
    for url, authenticated in refused:
        with pytest.raises(FiscalProviderError, match="destination_denied") as denial:
            await transport.request("GET", url, authenticated=authenticated)
        assert denial.value.no_document
    assert not resolved


def test_the_package_loads_nothing_of_the_first_trial():
    probe = (
        "import importlib, pkgutil, sys\n"
        "from argus.domain.business import invoicing\n"
        "names = [module.name for module in pkgutil.iter_modules(invoicing.__path__)]\n"
        "for name in names: importlib.import_module(f'{invoicing.__name__}.{name}')\n"
        "print(len(names) > 10, [name for name in sys.modules if 'sandbox' in name])"
    )
    ran = subprocess.run(
        [sys.executable, "-c", probe],
        env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert ran.stdout.strip() == "True []", ran.stdout + ran.stderr
