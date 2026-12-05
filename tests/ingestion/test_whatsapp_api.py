"""The WhatsApp HTTP surface: flag, verification, signature gate, linking, logs."""

import ast
import logging
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest
from argus.api import state as api_state
from argus.api.business_spaces import business_access, business_spaces
from argus.api.documents import documents_service
from argus.api.main import app
from argus.api.routers import business_setup
from argus.api.whatsapp import (
    WEBHOOK_PATH,
    build_whatsapp,
    configure_whatsapp,
    eligible_sender_businesses,
    whatsapp_runtime,
)
from argus.domain.business.scope import resolve_business_scope
from argus.domain.ingestion.whatsapp.replies import CloudApiTransport
from argus.domain.ingestion.whatsapp.store import InMemoryWhatsAppStore
from argus.domain.owner_scope import PERSONAL
from faker import Faker
from fastapi.testclient import TestClient
from loguru import logger

from tests.business_reading_support import ROUTE, turn_reading
from tests.ingestion.conftest import ALICE, ANONYMOUS_TOKEN, BOB, bearer
from tests.ingestion.whatsapp_link_support import ENGLISH_NOTICE, NOTICE, SYNTHETIC_TAX_ID
from tests.ingestion.whatsapp_support import (
    ALICE_PHONE,
    ENV,
    RECEIPT_PNG,
    VERIFY_TOKEN,
    FakeGraph,
    Media,
    encode,
    fixture,
    sign,
)

WEBHOOK = "/api/v1/webhooks/whatsapp"
LINK = "/api/v1/whatsapp/link"
CODES = "/api/v1/whatsapp/link-codes"


# For requests refused before the caller may see or accept the notice.
UNSHOWN_LINK = {"language": "es-419", "disclosure_token": "0" * 64}


def link_body(client: TestClient, headers: dict[str, str]) -> dict[str, str]:
    shown = client.get(LINK, headers=headers)
    assert shown.status_code == 200, shown.text
    return {"language": "es-419", "disclosure_token": shown.json()["disclosure_token"]}


@pytest.mark.parametrize(("language", "expected"), [("es-419", NOTICE), ("en", ENGLISH_NOTICE)], ids=["spanish", "english"])
def test_link_code_accepts_only_the_token_for_the_shown_notice(wa_client, language, expected):
    headers = bearer(ALICE)
    status = wa_client.get(LINK, params={"language": language}, headers=headers)
    assert status.status_code == 200
    assert status.json()["disclosure"] == expected
    body = {"language": language, "disclosure_token": status.json()["disclosure_token"]}
    assert wa_client.post(CODES, json=body, headers=headers).status_code == 201
    wrong_language = "en" if language == "es-419" else "es-419"
    refused = wa_client.post(CODES, json={**body, "language": wrong_language}, headers=headers)
    assert (refused.status_code, refused.json()["code"]) == (409, "whatsapp_consent_disclosure_stale")
    assert wa_client.post(CODES, json={**body, "disclosure": expected}, headers=headers).status_code == 422


def test_changed_server_notice_invalidates_only_the_previous_token(wa_client, monkeypatch):
    from argus.domain.ingestion.whatsapp.ai_consent import LINK_DISCLOSURES

    headers = bearer(ALICE)
    old_body = link_body(wa_client, headers)
    revised = NOTICE + " (v2)"
    monkeypatch.setitem(LINK_DISCLOSURES, "es-419", revised)
    refused = wa_client.post(CODES, json=old_body, headers=headers)
    assert (refused.status_code, refused.json()["code"]) == (409, "whatsapp_consent_disclosure_stale")
    shown = wa_client.get(LINK, headers=headers).json()
    assert shown["disclosure"] == revised
    accepted = wa_client.post(CODES, json={"disclosure_token": shown["disclosure_token"]}, headers=headers)
    assert accepted.status_code == 201, accepted.text


def test_workspace_and_setup_report_the_callers_own_whatsapp_link(wa_client, identities, monkeypatch):
    def channel(token: str) -> dict:
        workspace = wa_client.get("/api/v1/business/workspace", headers=bearer(token))
        return workspace.json()["receiving_channels"]["whatsapp"]

    def setup_step(token: str) -> bool | None:
        scope = SimpleNamespace(acting_person_id=identities[token]["id"])
        return business_setup._whatsapp(SimpleNamespace(scope=scope))

    not_linked = {"available": True, "linked": False, "last4": None}
    assert channel(ALICE) == not_linked
    assert setup_step(ALICE) is False
    link_alice(wa_client)
    shown = wa_client.get(LINK, headers=bearer(ALICE)).json()
    assert channel(ALICE) == {"available": True, "linked": True, "last4": ALICE_PHONE[-4:]}
    assert (shown["linked"], shown["last4"]) == (True, ALICE_PHONE[-4:])
    assert setup_step(ALICE) is True
    assert channel(BOB) == not_linked, "a number belongs to its person, not to a Business"
    assert setup_step(BOB) is False
    monkeypatch.setenv("CUADRAO_WHATSAPP_INTAKE_ENABLED", "false")
    assert channel(ALICE) == {"available": False, "linked": False, "last4": None}
    assert setup_step(ALICE) is None


def test_only_sender_link_reads_a_persons_link_from_the_store():
    src = Path(__file__).resolve().parents[2] / "src"
    store = src / "argus/domain/ingestion/whatsapp"
    mentions = {
        path.relative_to(src).as_posix(): text.count("destination_link")
        for path in src.rglob("*.py")
        if store not in path.parents and "destination_link" in (text := path.read_text())
    }
    assert mentions == {"argus/api/whatsapp.py": 1}, "a second reader of a person's link"
    owner = (src / "argus/api/whatsapp.py").read_text()
    [reader] = [
        node for node in ast.walk(ast.parse(owner))
        if isinstance(node, ast.FunctionDef) and "destination_link" in ast.get_source_segment(owner, node)
    ]
    assert reader.name == "sender_link"


def test_person_can_see_their_existing_link_after_losing_prepare(wa_client, monkeypatch):
    from argus.api import whatsapp

    link_alice(wa_client)
    from argus.domain.business.access import InMemoryAccessStore

    monkeypatch.setattr(whatsapp, "business_access", InMemoryAccessStore)
    answer = wa_client.get(LINK, headers=bearer(ALICE))
    assert answer.status_code == 200
    assert answer.json()["linked"] is True


def _hold_one_file_then_unlink(client: TestClient, graph: FakeGraph, identities: dict) -> None:
    owner = identities[ALICE]["id"]
    own = resolve_business_scope(business_spaces(), owner).owner.space_id
    link_alice(client)
    turn_reading(documents_service().business_receipt_consent, own, owner, enabled=False)
    graph.media["700000000000001"] = Media(RECEIPT_PNG, "image/png")
    assert post(client, fixture("image_message.json")).status_code == 200
    assert client.delete(LINK, headers=bearer(ALICE)).status_code == 204
    status = client.get(LINK, headers=bearer(ALICE)).json()
    assert (status["linked"], status["held_count"]) == (False, 1)


def _whatsapp_in_ajustes(client: TestClient, monkeypatch) -> bool:
    from argus.api.routers import profile

    monkeypatch.setattr(profile, "_apple_identity", lambda *_: None)
    me = client.get("/api/v1/me", headers=bearer(ALICE))
    assert me.status_code == 200, me.text
    return me.json()["whatsapp_settings"]


@pytest.mark.parametrize(
    ("case", "listed"),
    [
        ("whatsapp_off", False),
        ("no_link_no_held_file_no_business", False),
        ("linked_number_only", True),
        ("held_file_only", True),
        ("prepares_in_a_business", True),
    ],
)
def test_me_and_the_link_gate_give_one_answer_for_whatsapp_in_ajustes(
    wa_client, graph, identities, monkeypatch, case, listed
):
    from argus.api import whatsapp
    from argus.domain.business.access import InMemoryAccessStore

    if case == "whatsapp_off":
        link_alice(wa_client)
        monkeypatch.setenv("CUADRAO_WHATSAPP_INTAKE_ENABLED", "false")
    if case == "linked_number_only":
        link_alice(wa_client)
    if case == "held_file_only":
        _hold_one_file_then_unlink(wa_client, graph, identities)
    if case != "prepares_in_a_business":
        monkeypatch.setattr(whatsapp, "business_access", InMemoryAccessStore)

    assert _whatsapp_in_ajustes(wa_client, monkeypatch) is listed
    assert wa_client.get(LINK, headers=bearer(ALICE)).status_code == (200 if listed else 404)


def test_me_reads_nothing_for_whatsapp_while_it_is_off(wa_client, monkeypatch):
    from argus.api import whatsapp

    link_alice(wa_client)
    monkeypatch.setenv("CUADRAO_WHATSAPP_INTAKE_ENABLED", "false")
    read = []
    for reader in ("sender_link", "held_files", "business_access"):
        monkeypatch.setattr(whatsapp, reader, lambda *_, **__: read.append(1))
    assert _whatsapp_in_ajustes(wa_client, monkeypatch) is False
    assert read == []


def test_link_returns_fiscal_ids_only_for_the_senders_eligible_businesses(wa_client, identities):
    link_alice(wa_client)
    alice = identities[ALICE]["id"]
    own = resolve_business_scope(business_spaces(), alice).owner.space_id
    other = resolve_business_scope(business_spaces(), identities[BOB]["id"]).owner.space_id
    assert own != other
    response = wa_client.get(LINK, headers=bearer(ALICE))
    assert response.status_code == 200
    assert response.json()["receiving_businesses"] == [
        {"space_id": own, "name": "Mi negocio", "tax_id": {"type": "rnc", "value": "131456782"}}
    ]
    turn_reading(documents_service().business_receipt_consent, own, alice, enabled=False)
    assert wa_client.get(LINK, headers=bearer(ALICE)).json()["receiving_businesses"] == []


def test_the_link_is_the_only_consent_route(wa_client: TestClient) -> None:
    for method in ("GET", "POST", "DELETE"):
        response = wa_client.request(method, "/api/v1/whatsapp/ai-consent", headers=bearer(ALICE))
        assert response.status_code == 404


@pytest.fixture
def graph() -> FakeGraph:
    return FakeGraph()


@pytest.fixture
def wa_client(
    ingestion_env, gateway, identities, monkeypatch, graph
) -> Iterator[TestClient]:  # noqa: ANN001
    monkeypatch.setattr("argus.api.whatsapp._memory_tax_id", lambda _space: SYNTHETIC_TAX_ID)
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)
    with (
        patch.object(api_state, "supabase_gateway", gateway),
        TestClient(app) as test_client,
    ):
        runtime = whatsapp_runtime()
        assert runtime is not None and not runtime.intake.send_enabled()
        configure_whatsapp(
            build_whatsapp(
                runtime.settings,
                documents=documents_service(),
                spaces=business_spaces(),
                access=business_access(),
                store=InMemoryWhatsAppStore(
                    documents_service().hub.connections, business_access(), eligible_sender_businesses
                ),
                client=graph.client(),
                app_origin="https://app.test",
            )
        )
        # Linking needs a Business space; both people have started theirs.
        for token in (ALICE, BOB):
            response = test_client.post(
                "/api/v1/business/space", json={"name": "Mi negocio"}, headers=bearer(token)
            )
            assert response.status_code == 201, response.text
            reading = documents_service().business_receipt_consent
            reading.route_resolver = lambda: ROUTE
            turn_reading(reading, response.json()["id"], identities[token]["id"])
        yield test_client


def post(client: TestClient, body: dict, signature: str | None = None) -> httpx.Response:
    raw = encode(body)
    return client.post(
        WEBHOOK,
        content=raw,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": signature or sign(raw),
        },
    )


def link_alice(client: TestClient) -> None:
    issued = client.post(CODES, json=link_body(client, bearer(ALICE)), headers=bearer(ALICE))
    assert issued.status_code == 201, issued.text
    text = issued.json()["message_text"]
    assert post(client, fixture("text_link_code.json", text=text)).status_code == 200


def test_flag_off_answers_404_everywhere(client: TestClient) -> None:
    raw = encode(fixture("image_message.json"))
    responses = [
        client.get(WEBHOOK, params={"hub.mode": "subscribe"}),
        client.post(WEBHOOK, content=raw, headers={"X-Hub-Signature-256": sign(raw)}),
        client.post(CODES, json=UNSHOWN_LINK, headers=bearer(ALICE)),
        client.get("/api/v1/whatsapp/held-files", headers=bearer(ALICE)),
        client.get("/api/v1/whatsapp/held-files/00000000-0000-0000-0000-000000000001/preview", headers=bearer(ALICE)),
        client.post(
            "/api/v1/whatsapp/held-files/00000000-0000-0000-0000-000000000001/assign",
            headers=bearer(ALICE), json={"business_id": "00000000-0000-0000-0000-000000000002"},
        ),
        client.get(LINK, headers=bearer(ALICE)),
    ]
    assert all(r.status_code == 404 for r in responses)
    assert {r.json()["code"] for r in responses} == {"whatsapp_unavailable"}
    # Unlinking is never gated; with intake off nothing here holds a link.
    assert client.delete(LINK, headers=bearer(ALICE)).status_code == 204


@pytest.mark.parametrize(
    "flag", ["CUADRAO_WHATSAPP_INTAKE_ENABLED"]
)
def test_unlink_ends_the_link_and_unused_codes_while_off(
    wa_client: TestClient, monkeypatch, flag: str
) -> None:
    link_alice(wa_client)
    unused = wa_client.post(CODES, json=link_body(wa_client, bearer(ALICE)), headers=bearer(ALICE)).json()["message_text"]
    monkeypatch.setenv(flag, "false")
    raw = encode(fixture("image_message.json"))
    gated = [
        wa_client.post(CODES, json=UNSHOWN_LINK, headers=bearer(ALICE)),
        wa_client.get(LINK, headers=bearer(ALICE)),
        wa_client.post(WEBHOOK, content=raw, headers={"X-Hub-Signature-256": sign(raw)}),
    ]
    assert [(r.status_code, r.json()["code"]) for r in gated] == [
        (404, "whatsapp_unavailable")
    ] * 3

    assert wa_client.delete(LINK, headers=bearer(ALICE)).status_code == 204
    assert wa_client.delete(LINK).status_code == 401

    monkeypatch.setenv(flag, "true")
    assert wa_client.get(LINK, headers=bearer(ALICE)).json()["linked"] is False
    post(wa_client, fixture("text_link_code.json", id="wamid.LATE", text=unused))
    assert wa_client.get(LINK, headers=bearer(ALICE)).json()["linked"] is False


def test_verify_challenge(wa_client: TestClient) -> None:
    ok = wa_client.get(
        WEBHOOK,
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": VERIFY_TOKEN,
            "hub.challenge": "1158201444",
        },
    )
    assert (ok.status_code, ok.text) == (200, "1158201444")
    wrong = wa_client.get(
        WEBHOOK,
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "guess",
            "hub.challenge": "1158201444",
        },
    )
    assert wrong.status_code == 403


def test_bad_signature_is_401_before_parsing(
    wa_client: TestClient, graph, identities
) -> None:  # noqa: ANN001
    link_alice(wa_client)
    graph.media["700000000000001"] = Media(RECEIPT_PNG, "image/png")
    garbage = wa_client.post(
        WEBHOOK, content=b"{not json", headers={"X-Hub-Signature-256": "sha256=00"}
    )
    unsigned = wa_client.post(WEBHOOK, content=b"{not json")
    forged = post(
        wa_client,
        fixture("image_message.json", id="wamid.FORGED"),
        signature=sign(b"another body"),
    )
    assert [r.status_code for r in (garbage, unsigned, forged)] == [401, 401, 401]
    assert {r.json()["code"] for r in (garbage, unsigned, forged)} == {
        "whatsapp_webhook_rejected"
    }
    assert graph.requests == []
    alice = identities[ALICE]["id"]
    assert documents_service().hub.connections.list(user_id=alice, scope=PERSONAL) == []


def test_signed_garbage_is_400(wa_client: TestClient) -> None:
    raw = b'{"object": "page"}'
    response = wa_client.post(
        WEBHOOK, content=raw, headers={"X-Hub-Signature-256": sign(raw)}
    )
    assert (response.status_code, response.json()["code"]) == (
        400,
        "whatsapp_webhook_invalid",
    )


def test_signed_account_update_is_acknowledged(
    wa_client: TestClient, faker: Faker
) -> None:
    response = post(
        wa_client,
        {
            "object": "whatsapp_business_account",
            "entry": [
                {
                    "id": faker.uuid4(),
                    "changes": [
                        {"field": "account_update", "value": {"event": "ACCOUNT_UPDATE"}}
                    ],
                }
            ],
        },
    )

    assert (response.status_code, response.json()) == (200, {"received": True})


def test_link_capture_status_and_revoke_over_http(
    wa_client: TestClient,
    graph,
    identities,  # noqa: ANN001
) -> None:
    owner = identities[ALICE]["id"]
    business = resolve_business_scope(business_spaces(), owner).owner
    body = link_body(wa_client, bearer(ALICE))
    issued = wa_client.post(CODES, json=body, headers=bearer(ALICE)).json()
    assert issued["message_text"] == f"CUADRAO {issued['code']}"
    assert issued["wa_me_url"] == (
        f"https://wa.me/15550009999?text=CUADRAO%20{issued['code']}"
    )
    assert wa_client.get(LINK, headers=bearer(ALICE)).json() == {
        "receiving_businesses": [{"space_id": business.space_id, "name": "Mi negocio", "tax_id": SYNTHETIC_TAX_ID.model_dump()}],
        "held_count": 0,
        "disclosure": NOTICE,
        "disclosure_token": body["disclosure_token"],
        "linked": False,
        "last4": None,
        "linked_at": None,
        "reply_language": None,
    }
    assert post(
        wa_client, fixture("text_link_code.json", text=issued["message_text"])
    ).json() == {"received": True}
    status = wa_client.get(LINK, headers=bearer(ALICE)).json()
    assert (status["linked"], status["last4"]) == (True, "1234")

    turn_reading(documents_service().business_receipt_consent, business.space_id, owner, enabled=False)
    graph.media["700000000000001"] = Media(RECEIPT_PNG, "image/png")
    assert post(wa_client, fixture("image_message.json")).status_code == 200
    assert post(wa_client, fixture("image_message.json")).status_code == 200
    connections = documents_service().hub.connections
    assert connections.list(user_id=owner, scope=business) == []
    [connection] = connections.list(user_id=owner, scope=PERSONAL)
    document = documents_service().get(
        user_id=owner, connection_id=connection.id, scope=PERSONAL
    )
    assert (document.status, document.consent) == ("saved", False)
    status = wa_client.get(LINK, headers=bearer(ALICE)).json()
    assert status["linked"] and status["held_count"] == 1

    assert wa_client.delete(LINK, headers=bearer(ALICE)).status_code == 204
    assert wa_client.get(LINK, headers=bearer(ALICE)).json()["linked"] is False


def test_anonymous_sessions_cannot_create_link_codes(wa_client: TestClient) -> None:
    assert wa_client.post(CODES, headers=bearer(ANONYMOUS_TOKEN)).status_code == 401
    assert wa_client.post(CODES).status_code == 401


def test_unfinished_delivery_answers_503_and_redelivery_resumes(
    wa_client: TestClient,
    graph,
    monkeypatch,
    identities,  # noqa: ANN001
) -> None:
    link_alice(wa_client)
    graph.media["700000000000001"] = Media(RECEIPT_PNG, "image/png")
    destination = whatsapp_runtime().intake.destination
    original = destination.capture
    calls = []

    async def crash_once(**kwargs):  # noqa: ANN003, ANN202
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("process interrupted")
        return await original(**kwargs)

    monkeypatch.setattr(destination, "capture", crash_once)
    first = post(wa_client, fixture("image_message.json"))
    assert (first.status_code, first.json()["code"]) == (503, "whatsapp_webhook_retry")
    assert post(wa_client, fixture("image_message.json")).status_code == 200
    assert post(wa_client, fixture("image_message.json")).status_code == 200
    owner = identities[ALICE]["id"]
    business = resolve_business_scope(business_spaces(), owner).owner
    assert (
        len(documents_service().hub.connections.list(user_id=owner, scope=business)) == 1
    )
    assert len(calls) == 2


def test_logs_carry_no_number_text_or_media_id(
    wa_client: TestClient,
    graph,
    caplog,  # noqa: ANN001
) -> None:
    lines: list[str] = []
    sink = logger.add(
        lambda message: lines.append(str(message)), format="{message} {extra}"
    )
    caplog.set_level("DEBUG")
    try:
        link_alice(wa_client)
        graph.media["700000000000001"] = Media(RECEIPT_PNG, "image/png")
        post(wa_client, fixture("image_message.json"))
        post(wa_client, fixture("text_message.json"))
        post(
            wa_client, fixture("image_message.json", sender="15550109999", id="wamid.X2")
        )
        post(wa_client, fixture("audio_message.json"), signature="sha256=00")
    finally:
        logger.remove(sink)
    captured = "\n".join(lines) + "\n" + caplog.text
    assert "WhatsApp message settled" in captured
    for secret in (
        ALICE_PHONE,
        "15550109999",
        "700000000000001",
        "wamid.",
        "Hola",
        "CUADRAO",
    ):
        assert secret not in captured, secret


@pytest.mark.asyncio
async def test_cloud_api_transport_posts_a_reply_to_the_configured_number() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"messages": [{"id": "wamid.REPLY"}]})

    transport = CloudApiTransport(
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        access_token="test-access-token",
        phone_number_id="100000000000001",
        graph_api_version="v23.0",
    )
    await transport.send({"to": "15550101234"})
    [request] = seen
    assert str(request.url) == "https://graph.facebook.com/v23.0/100000000000001/messages"
    assert request.headers["Authorization"] == "Bearer test-access-token"


def test_redelivery_during_a_live_claim_answers_503(wa_client: TestClient, graph) -> None:  # noqa: ANN001
    link_alice(wa_client)
    graph.media["700000000000001"] = Media(RECEIPT_PNG, "image/png")
    intake = whatsapp_runtime().intake
    now = intake.clock()
    intake.store.claim(
        provider_message_key=intake.keys.message("wamid.SYNTHETIC0001"),
        sender_hash=intake.keys.sender(ALICE_PHONE),
        now=now,
        claim_until=now + timedelta(seconds=90),
    )
    response = post(wa_client, fixture("image_message.json"))
    assert (response.status_code, response.json()["code"]) == (
        503,
        "whatsapp_webhook_retry",
    )
    assert graph.requests == []


def test_access_log_redacts_only_the_webhook_query() -> None:
    assert WEBHOOK_PATH in {route.path for route in app.routes}
    access = logging.getLogger("uvicorn.access")

    def line(path: str) -> str:
        record = access.makeRecord(
            "uvicorn.access",
            logging.INFO,
            __file__,
            0,
            '%s - "%s %s HTTP/%s" %d',
            ("127.0.0.1:5000", "GET", path, "1.1", 200),
            None,
        )
        assert all(f.filter(record) for f in access.filters)
        return record.getMessage()

    secret = f"{WEBHOOK_PATH}?hub.mode=subscribe&hub.verify_token={VERIFY_TOKEN}&hub.challenge=1"
    assert line(secret) == (
        f'127.0.0.1:5000 - "GET {WEBHOOK_PATH}?<redacted> HTTP/1.1" 200'
    )
    other = "/api/v1/financial-documents?limit=5"
    assert line(other) == f'127.0.0.1:5000 - "GET {other} HTTP/1.1" 200'


def test_link_code_carries_the_web_language_to_the_link(wa_client: TestClient) -> None:
    refused = wa_client.post(CODES, json={"language": "fr"}, headers=bearer(ALICE))
    assert refused.status_code == 422
    body = link_body(wa_client, bearer(ALICE))
    wrong_language = wa_client.post(CODES, json={**body, "language": "en"}, headers=bearer(ALICE))
    assert wrong_language.status_code == 409
    issued = wa_client.post(CODES, json=body, headers=bearer(ALICE))
    assert issued.status_code == 201
    post(wa_client, fixture("text_link_code.json", text=issued.json()["message_text"]))
    assert wa_client.get(LINK, headers=bearer(ALICE)).json()["reply_language"] == "es-419"


def test_unlink_answers_503_when_the_link_store_cannot_be_reached(
    wa_client: TestClient, monkeypatch
) -> None:
    import psycopg
    from argus.api.routers import whatsapp as routes

    class Unreachable:
        def revoke(self, **_: object) -> bool:
            raise psycopg.OperationalError("connection refused")

    monkeypatch.setattr(routes, "link_store", lambda: Unreachable())
    refused = wa_client.delete(LINK, headers=bearer(ALICE))
    assert (refused.status_code, refused.json()["code"]) == (
        503,
        "whatsapp_link_unavailable",
    )


def test_held_list_only_offers_the_signed_in_senders_receiving_businesses(
    wa_client, identities
):
    owner = identities[ALICE]["id"]
    own = resolve_business_scope(business_spaces(), owner).owner.space_id
    other = resolve_business_scope(business_spaces(), identities[BOB]["id"]).owner.space_id
    response = wa_client.get("/api/v1/whatsapp/held-files", headers=bearer(ALICE))
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    assert response.json() == {
        "files": [],
        "receiving_businesses": [{"space_id": own, "name": "Mi negocio"}],
    }
    assert other not in response.text
