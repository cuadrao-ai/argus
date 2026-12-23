"""/api/v1/business called the way web/lib/business-api.ts calls it."""

from __future__ import annotations

import asyncio
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

import pytest
from argus.api.business_spaces import business_spaces
from argus.api.documents import documents_service
from argus.api.financial_accounts import financial_accounts_service
from argus.api.ingestion import ingestion_hub
from argus.domain.business.receipt_consent import SCOPE_VERSION
from argus.domain.business.scope import BusinessScope, resolve_business_scope
from argus.domain.business.service import BusinessService
from argus.domain.business.space_name import MAX_NAME_LENGTH
from argus.domain.owner_scope import PERSONAL
from argus.domain.recording.errors import AccountNotFound
from faker import Faker
from fastapi.testclient import TestClient
from httpx import Response

from tests.business.conftest import ALICE, BOB
from tests.business.receipt_stub import ReceiptStub, receipt_date, receipt_purchase
from tests.personal_documents_support import personal_checking_account, save_personal

BASE = "/api/v1/business"
RECEIPT = (
    Path(__file__).parents[1] / "document_extraction_fixtures/receipt-dop.png"
).read_bytes()


def evidence() -> dict:
    return {
        "merchant": "FERRETERIA LA ESQUINA SRL",
        "occurred_on": receipt_date(),
        "total": "3450.00",
        "currency": "DOP",
        "tax": "526.27",
        "tip": None,
        "service": None,
        "lines": [
            {"description": "Pintura blanca 1 gal", "amount": "1850.00"},
            {"description": "Brochas x3", "amount": "1073.73"},
        ],
    }


class Owner:
    """One signed-in person's calls, with the headers the web client sends."""

    def __init__(self, client: TestClient, token: str, person: str = "") -> None:
        self.client = client
        self.person = person
        self.auth = {"Authorization": f"Bearer {token}"}

    def scope(self) -> BusinessScope:
        spaces = business_spaces()
        assert spaces is not None
        scope = resolve_business_scope(spaces, self.person)
        assert scope is not None
        return scope

    def start(self, body: dict | None = None):
        return self.client.post(BASE + "/space", json=body or {}, headers=self.auth)

    def get(self, path: str, **params: str):
        return self.client.get(BASE + path, params=params, headers=self.auth)

    def post(self, path: str, body: object = None, key: str | None = None, **headers):
        if path == "/receipt-reading" and key is None:
            key = str(uuid4())
        if key is not None:
            headers["Idempotency-Key"] = key
        return self.client.post(BASE + path, json=body, headers={**self.auth, **headers})

    def reading_status(self, **params: str) -> dict:
        response = self.get("/workspace", **params)
        assert response.status_code == 200, response.text
        setting = response.json()["receipt_reading"]
        assert setting is not None
        return setting

    def reading(self, enabled: bool):
        shown = self.reading_status()
        return self.post(
            "/receipt-reading",
            {
                "enabled": enabled,
                "scope_version": SCOPE_VERSION,
                "disclosure_token": shown["disclosure_token"],
            },
        )

    def account(self, currency: str = "DOP", nickname: str = "Operating") -> str:
        created = self.post(
            "/accounts",
            {"nickname": nickname, "type": "checking", "currency": currency},
            key=str(uuid4()),
        )
        assert created.status_code == 201, created.text
        return created.json()["id"]

    def upload(
        self,
        content: bytes = RECEIPT,
        consent: bool = True,
        name: str = "recibo.png",
        media_type: str = "image/png",
    ):
        headers = {
            **self.auth,
            "Content-Type": media_type,
            "Idempotency-Key": str(uuid4()),
            "X-Document-Filename": quote(name),
        }
        shown = self.reading_status()
        if not consent and shown["enabled"]:
            assert (
                self.post(
                    "/receipt-reading", {"enabled": False, "scope_version": SCOPE_VERSION}
                ).status_code
                == 200
            )
        if consent:
            if not shown["enabled"]:
                enabled = self.post(
                    "/receipt-reading",
                    {
                        "enabled": True,
                        "scope_version": shown["scope_version"],
                        "disclosure_token": shown["disclosure_token"],
                    },
                )
                assert enabled.status_code == 200, enabled.text
            headers["X-Extraction-Consent"] = "true"
        return self.client.post(BASE + "/receipts", content=content, headers=headers)

    def resolve_receipt(
        self, receipt_id: str, version: int, **fields: str | None
    ) -> Response:
        """Seed the import resolution before exercising a surviving endpoint."""
        service = BusinessService(documents_service(), ingestion_hub().sink)
        scope = self.scope()
        version = asyncio.run(
            service.start_entry(scope, receipt_id, version, fields.get("account_id"))
        )
        service.review(scope, receipt_id, version, fields)
        return self.get(f"/receipts/{receipt_id}")

    def confirm(self, receipt_id: str, version: int, key: str):
        return self.post(f"/receipts/{receipt_id}/confirm", {"version": version}, key=key)

    def detail(self, receipt_id: str) -> dict:
        found = self.get(f"/receipts/{receipt_id}")
        assert found.status_code == 200, found.text
        return found.json()


def started(owner: Owner) -> Owner:
    assert owner.start().status_code == 201
    return owner


@pytest.fixture
def alice(biz: TestClient, identities) -> Owner:  # noqa: ANN001
    return started(Owner(biz, ALICE, identities[ALICE]["id"]))


@pytest.fixture
def bob(biz: TestClient, identities) -> Owner:  # noqa: ANN001
    return started(Owner(biz, BOB, identities[BOB]["id"]))


def prepared(alice: Owner) -> str:
    uploaded = alice.upload()
    assert uploaded.status_code == 200, uploaded.text
    return uploaded.json()["id"]


def test_document_intake_off_keeps_saved_receipts_and_owner_actions(
    alice: Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    account = alice.account()
    receipt_id = prepared(alice)
    monkeypatch.setenv("ARGUS_DOCUMENT_EXTRACTION_ENABLED", "false")

    assert alice.get("/space").status_code == 200
    assert receipt_id in [r["id"] for r in alice.get("/receipts").json()["items"]]
    source = alice.get(f"/receipts/{receipt_id}/source")
    assert source.status_code == 200
    assert source.headers["content-type"] == "image/jpeg"
    assert source.content.startswith(b"\xff\xd8") and source.content != RECEIPT
    refused = [
        alice.upload(content=RECEIPT + b"new"),
        alice.post(
            f"/receipts/{receipt_id}/prepare", None, **{"X-Extraction-Consent": "true"}
        ),
    ]
    assert [r.status_code for r in refused] == [404, 404]

    version = alice.resolve_receipt(
        receipt_id, alice.detail(receipt_id)["version"], account_id=account
    ).json()["version"]
    confirmed = alice.confirm(receipt_id, version, str(uuid4()))
    assert confirmed.json()["status"] == "confirmed", confirmed.text


def test_business_is_off_while_ingestion_is_off(
    biz: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    alice = Owner(biz, ALICE)
    monkeypatch.setenv("ARGUS_INGESTION_ENABLED", "false")
    off = [
        alice.start(),
        alice.get("/space"),
        alice.get("/receipts"),
        biz.patch(f"{BASE}/space", json={"name": "Taller"}, headers=alice.auth),
    ]
    assert [r.status_code for r in off] == [404] * 4


def test_flag_on_still_requires_a_registered_session(biz: TestClient) -> None:
    assert biz.get(f"{BASE}/workspace").status_code == 401
    assert biz.post(f"{BASE}/space", json={}).status_code == 401


def test_every_route_waits_for_the_space_and_starting_it_is_idempotent(
    biz: TestClient,
) -> None:
    alice = Owner(biz, ALICE)
    receipt = f"/receipts/{uuid4()}"
    before = [
        alice.get("/workspace"),
        alice.get("/receipts"),
        alice.get(receipt),
        alice.get("/expenses", **{"from": "2026-10-01", "to": "2026-10-31"}),
        alice.get("/overview", **{"from": "2026-10-01", "to": "2026-10-31"}),
        alice.get("/updates"),
        alice.get("/search", q="ferreteria"),
        alice.get("/space"),
        biz.patch(f"{BASE}/space", json={"name": "Taller"}, headers=alice.auth),
    ]
    assert [(r.status_code, r.json()["code"]) for r in before] == [
        (404, "business_space_missing")
    ] * 9
    first = alice.start()
    assert first.status_code == 201
    assert first.json()["name"] is None
    again = alice.start({"name": "Otro nombre"})
    assert (again.status_code, again.json()) == (200, first.json())
    renamed = biz.patch(
        f"{BASE}/space", json={"name": "  Taller Gómez "}, headers=alice.auth
    )
    assert renamed.json() == {
        "id": first.json()["id"],
        "name": "Taller Gómez",
        "country": "DO",
        "currency": "DOP",
        "logo_url": None,
    }
    assert alice.get("/space").json() == renamed.json()
    assert alice.get("/workspace").status_code == 200
    bob = Owner(biz, BOB)
    english = bob.start({"language": "en"})
    assert (english.status_code, english.json()["name"]) == (201, None)
    assert english.json()["id"] != first.json()["id"]
    assert alice.get("/space").json()["name"] == "Taller Gómez"
    refused = [
        alice.start({"name": "   "}),
        biz.patch(
            f"{BASE}/space", json={"name": "x" * (MAX_NAME_LENGTH + 1)}, headers=alice.auth
        ),
        alice.start({"space_id": first.json()["id"]}),
    ]
    assert [r.status_code for r in refused] == [422, 422, 422]


def test_business_and_personal_never_see_each_other(alice: Owner) -> None:
    personal_id = personal_checking_account(alice.person).account.id
    business_id = alice.account("DOP", "Caja")
    assert [a["id"] for a in alice.get("/workspace").json()["accounts"]] == [business_id]
    accounts = financial_accounts_service()
    assert accounts is not None
    listed = accounts.list_accounts(user_id=alice.person, scope=PERSONAL)
    assert [a.account.id for a in listed] == [personal_id]
    with pytest.raises(AccountNotFound):
        accounts.get(user_id=alice.person, account_id=business_id, scope=PERSONAL)
    expense = {
        "account_id": personal_id,
        "amount": "125.00",
        "occurred_on": receipt_date(),
        "merchant": "Colmado",
        "category_id": None,
    }
    refused = alice.post("/expenses", expense, key=str(uuid4()))
    assert refused.status_code == 404, refused.text
    assert refused.json()["code"] == "financial_account_not_found"
    receipt_id = prepared(alice)
    personal_document = save_personal(alice.client, alice.person, consent=False).connection_id
    assert personal_document != receipt_id
    assert [r["id"] for r in alice.get("/receipts", view="all").json()["items"]] == [
        receipt_id
    ]
    assert alice.get(f"/receipts/{personal_document}").status_code == 404


def test_workspace_lists_expense_accounts_and_document_limits(alice: Owner) -> None:
    empty = alice.get("/workspace").json()
    assert empty["accounts"] == [] and empty["currencies"] == []
    dop = alice.account("DOP", "Operating")
    usd = alice.account("USD", "Card")
    workspace = alice.get("/workspace")
    assert workspace.headers["Cache-Control"] == "no-store"
    assert workspace.json() == {
        "records_default_currency": "DOP",
        "country": "DO",
        "currency": "DOP",
        "accounts": [
            {"id": dop, "nickname": "Operating", "type": "checking", "currency": "DOP"},
            {"id": usd, "nickname": "Card", "type": "checking", "currency": "USD"},
        ],
        "currencies": ["DOP", "USD"],
        "invoicing_available": False,
        "settlement_available": False,
        "typed_notes_available": False,
        "receipt_parts_available": False,
        "receiving_channels": {
            "email": {"available": False},
            "whatsapp": {"available": False, "linked": False, "last4": None},
        },
        "logo_url": None,
        "receipt_reading": empty["receipt_reading"],
        "receipt_limits": {
            "max_bytes": 10485760,
            "part_media_types": ["application/pdf", "image/jpeg", "image/png"],
            "media_types": [
                "application/pdf",
                "image/jpeg",
                "image/png",
                "text/plain",
                "text/csv",
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                "application/xml",
                "text/xml",
                "message/rfc822",
            ],
        },
    }


def test_workspace_says_whether_invoicing_is_on(alice: Owner, monkeypatch) -> None:  # noqa: ANN001
    """One answer feeds the workspace read and gates the invoicing routes: the
    switch on and the fiscal provider wired, else nothing is offered."""
    state = alice.client.app.state

    def refused() -> bool:
        response = alice.get("/customers")
        return response.status_code == 404 and response.json()["detail"] == "business_invoicing_unavailable"

    monkeypatch.setenv("CUADRAO_BUSINESS_INVOICING_ENABLED", "false")
    state.fiscal_sandbox = object()
    assert alice.get("/workspace").json()["invoicing_available"] is False
    assert refused()
    monkeypatch.setenv("CUADRAO_BUSINESS_INVOICING_ENABLED", "true")
    state.fiscal_sandbox = None
    assert alice.get("/workspace").json()["invoicing_available"] is False
    assert refused()
    state.fiscal_sandbox = object()
    assert alice.get("/workspace").json()["invoicing_available"] is True
    assert not refused()
    state.fiscal_sandbox = None


def test_create_account_needs_a_key_and_replays(alice: Owner) -> None:
    body = {"nickname": "Caja chica", "type": "cash", "currency": "DOP"}
    assert alice.post("/accounts", body).json()["code"] == "idempotency_key_required"
    first = alice.post("/accounts", body, key="acct-1")
    again = alice.post("/accounts", body, key="acct-1")
    assert (first.status_code, again.status_code) == (201, 200)
    assert again.json() == first.json()
    assert first.json()["nickname"] == "Caja chica"
    refused = alice.post("/accounts", {**body, "type": "property"}, key="acct-2")
    assert refused.status_code == 422


@pytest.mark.parametrize(
    ("key", "status", "code"),
    [
        ("   ", 400, "idempotency_key_required"),
        ("has space", 422, "validation_error"),
        ("x" * 129, 422, "validation_error"),
    ],
)
def test_account_creation_uses_the_shared_idempotency_key_grammar(alice, key, status, code):
    result = alice.post("/accounts", {"type": "cash", "currency": "DOP", "nickname": "Caja"}, key=key)
    assert (result.status_code, result.json()["code"]) == (status, code)


def test_upload_with_consent_prepares_a_reviewable_receipt(
    alice: Owner, stub: ReceiptStub
) -> None:
    uploaded = alice.upload(name="recibo ferretería.png")
    assert uploaded.status_code == 200, uploaded.text
    summary = uploaded.json()
    assert (summary["status"], summary["channel"], summary["filename"]) == (
        "queued",
        "web",
        "recibo ferretería.png",
    )
    assert summary["title"] == summary["filename"]
    assert summary["media_type"] == "image/png"
    assert summary["size_bytes"] == len(RECEIPT)
    detail = alice.detail(summary["id"])
    assert stub.calls == [summary["id"]]
    assert {
        key: detail[key]
        for key in (
            "status",
            "merchant",
            "occurred_on",
            "amount",
            "currency",
            "account_id",
            "expense_id",
            "missing_fields",
            "evidence",
        )
    } == {
        "status": "review_ready",
        "merchant": "FERRETERIA LA ESQUINA SRL",
        "occurred_on": receipt_date(),
        "amount": "3450",
        "currency": "DOP",
        "account_id": None,
        "expense_id": None,
        "missing_fields": ["account_id"],
        "evidence": evidence(),
    }
    assert detail["version"] >= 1
    [listed] = alice.get("/receipts", view="inbox").json()["items"]
    assert listed["id"] == summary["id"] and listed["status"] == "review_ready"
    assert listed["title"] == detail["title"] == detail["merchant"]


def test_upload_rejects_what_documents_reject(alice: Owner) -> None:
    missing_key = alice.client.post(
        BASE + "/receipts",
        content=RECEIPT,
        headers={**alice.auth, "Content-Type": "image/png"},
    )
    assert missing_key.json()["code"] == "idempotency_key_required"
    gif = alice.client.post(
        BASE + "/receipts",
        content=b"GIF89a",
        headers={**alice.auth, "Content-Type": "image/gif", "Idempotency-Key": "k"},
    )
    assert (gif.status_code, gif.json()["code"]) == (
        415,
        "document_media_type_unsupported",
    )


def test_saved_receipt_prepares_only_with_consent(
    alice: Owner, stub: ReceiptStub
) -> None:
    uploaded = alice.upload(consent=False).json()
    assert uploaded["status"] == "saved"
    receipt = alice.detail(uploaded["id"])
    assert receipt["draft_id"] is None
    assert receipt["title"] == uploaded["title"] == receipt["filename"]
    assert (receipt["version"], receipt["evidence"], receipt["missing_fields"]) == (
        0,
        None,
        ["account_id", "amount", "currency", "occurred_on"],
    )
    refused = alice.post(f"/receipts/{uploaded['id']}/prepare")
    assert (refused.status_code, refused.json()["code"]) == (
        422,
        "document_extraction_consent_required",
    )
    assert stub.calls == []
    shown = alice.reading_status()
    enabled = alice.post(
        "/receipt-reading",
        {
            "enabled": True,
            "scope_version": shown["scope_version"],
            "disclosure_token": shown["disclosure_token"],
        },
    )
    assert enabled.status_code == 200, enabled.text
    assert alice.detail(uploaded["id"])["status"] == "review_ready"
    assert alice.detail(uploaded["id"])["status"] == "review_ready"
    assert stub.calls == [uploaded["id"]]


def test_removed_receipt_review_cannot_change_an_unreadable_receipt(
    alice: Owner, stub: ReceiptStub
) -> None:
    stub.readable = False
    receipt_id = prepared(alice)
    before = alice.detail(receipt_id)
    assert before["error_code"] == "unreadable_document"
    refused = alice.client.patch(
        f"{BASE}/receipts/{receipt_id}/review",
        json={"version": before["version"], "fields": {"merchant": "Colmado"}},
        headers=alice.auth,
    )
    assert refused.status_code == 404
    assert alice.detail(receipt_id) == before


def test_confirm_refuses_missing_fields_and_currency_mismatch(alice: Owner) -> None:
    receipt_id = prepared(alice)
    version = alice.detail(receipt_id)["version"]
    missing = alice.confirm(receipt_id, version, "c-1")
    assert (missing.status_code, missing.json()["code"]) == (422, "missing_fields")
    usd = alice.account("USD", "Card")
    version = alice.resolve_receipt(receipt_id, version, account_id=usd).json()["version"]
    mismatch = alice.confirm(receipt_id, version, "c-2")
    assert (mismatch.status_code, mismatch.json()["code"]) == (422, "currency_mismatch")
    dop = alice.account("DOP")
    version = alice.resolve_receipt(receipt_id, version, account_id=dop, amount="10.001").json()[
        "version"
    ]
    precision = alice.confirm(receipt_id, version, "c-3")
    assert (precision.status_code, precision.json()["code"]) == (422, "amount_precision")
    assert alice.get(
        "/expenses", **{"from": receipt_date(), "to": receipt_date()}
    ).json() == {"items": []}


def test_confirm_saves_one_expense_across_replays(alice: Owner) -> None:
    receipt_id = prepared(alice)
    account = alice.account()
    version = alice.resolve_receipt(
        receipt_id,
        alice.detail(receipt_id)["version"],
        account_id=account,
        merchant="Ferretería La Esquina",
    ).json()["version"]
    confirmed = alice.confirm(receipt_id, version, "confirm-1")
    assert confirmed.status_code == 200, confirmed.text
    body = confirmed.json()
    assert (body["status"], body["merchant"]) == ("confirmed", "Ferretería La Esquina")
    expense_id = body["expense_id"]
    replay = alice.confirm(receipt_id, version, "confirm-1").json()
    other_key = alice.confirm(receipt_id, version, "confirm-2").json()
    assert replay["expense_id"] == other_key["expense_id"] == expense_id
    assert alice.get(
        "/expenses", **{"from": receipt_date(), "to": receipt_date()}
    ).json() == {
        "items": [
            {
                "id": expense_id,
                "merchant": "Ferretería La Esquina",
                "amount": "3450.00",
                "currency": "DOP",
                "category_id": None,
                "account_id": account,
                "occurred_on": receipt_date(),
                "receipt_id": receipt_id,
                "fiscal_known": True,
            }
        ]
    }
    assert alice.get("/receipts", view="inbox").json() == {
        "items": [],
        "activity": {
            "reading_count": 0,
            "unread_count": 0,
            "presentation": "none",
            "pending_review_count": 0,
            "bandeja_listo_count": 0,
            "bandeja_attention_count": 0,
            "ready_to_review_count": 0,
            "por_igualar_count": None,
            "confirmed_count": 1,
            "dismissed_count": 0,
            "bandeja_eliminados_count": 0,
        },
        "due_at": None,
    }
    [saved] = alice.get("/receipts", view="all").json()["items"]
    assert (saved["status"], saved["expense_id"]) == ("confirmed", expense_id)


def test_manual_expense_is_canonical_and_replays(alice: Owner) -> None:
    account = alice.account()
    entered = {
        "account_id": account,
        "amount": "1250.00",
        "occurred_on": "2026-10-04",
        "merchant": "Comedor Doña Ana",
        "category_id": "dining",
    }
    first = alice.post("/expenses", entered, key="exp-1")
    again = alice.post("/expenses", entered, key="exp-1")
    assert (first.status_code, again.status_code) == (201, 201)
    assert (
        first.json()
        == again.json()
        == {
            "id": first.json()["id"],
            "merchant": "Comedor Doña Ana",
            "amount": "1250.00",
            "currency": "DOP",
            "category_id": "dining",
            "account_id": account,
            "occurred_on": "2026-10-04",
            "receipt_id": None,
            "fiscal_known": True,
        }
    )
    conflict = alice.post("/expenses", {**entered, "amount": "99.00"}, key="exp-1")
    assert (conflict.status_code, conflict.json()["code"]) == (
        409,
        "idempotency_conflict",
    )
    precision = alice.post("/expenses", {**entered, "amount": "1.001"}, key="exp-2")
    assert (precision.status_code, precision.json()["code"]) == (422, "amount_precision")
    listed = alice.get("/expenses", **{"from": "2026-10-04", "to": "2026-10-04"}).json()
    assert [item["id"] for item in listed["items"]] == [first.json()["id"]]
    assert alice.get(
        "/expenses", **{"from": "2026-10-05", "to": "2026-10-31"}
    ).json() == {"items": []}


def test_overview_totals_each_currency_and_counts_the_inbox(alice: Owner) -> None:
    dop, usd = alice.account("DOP"), alice.account("USD", "Card")
    for account, amount in ((dop, "1000.50"), (dop, "200.00"), (usd, "24.00")):
        alice.post(
            "/expenses",
            {"account_id": account, "amount": amount, "occurred_on": receipt_date()},
            key=str(uuid4()),
        )
    prepared(alice)
    alice.post("/receipt-reading", {"enabled": False, "scope_version": SCOPE_VERSION})
    alice.upload(content=RECEIPT + b"\0", consent=False)
    overview = alice.get("/overview", **{"from": receipt_date(), "to": receipt_date()}).json()
    assert {
        key: overview[key]
        for key in (
            "from",
            "to",
            "totals",
            "bandeja_listo_count",
            "bandeja_attention_count",
        )
    } == {
        "from": receipt_date(),
        "to": receipt_date(),
        "totals": [
            {"currency": "DOP", "amount": "1200.50", "count": 2},
            {"currency": "USD", "amount": "24.00", "count": 1},
        ],
        "bandeja_listo_count": 0,
        "bandeja_attention_count": 2,
    }
    assert overview["last_received_at"] is not None
    assert overview["last_confirmed_at"] is not None


def test_updates_follow_receipt_states(alice: Owner) -> None:
    receipt_id = prepared(alice)
    account = alice.account()
    assert [
        (u["kind"], u["receipt_id"]) for u in alice.get("/updates").json()["items"]
    ] == [("receipt_ready", receipt_id)]
    version = alice.resolve_receipt(
        receipt_id, alice.detail(receipt_id)["version"], account_id=account
    )
    expense_id = alice.confirm(receipt_id, version.json()["version"], "k").json()[
        "expense_id"
    ]
    [update] = alice.get("/updates").json()["items"]
    assert {key: update[key] for key in ("id", "kind", "expense_id", "label")} == {
        "id": f"expense_confirmed:{receipt_id}",
        "kind": "expense_confirmed",
        "expense_id": expense_id,
        "label": "FERRETERIA LA ESQUINA SRL",
    }


def test_source_returns_only_rebuilt_bytes_to_the_owner(alice: Owner, bob: Owner) -> None:
    receipt_id = prepared(alice)
    source = alice.get(f"/receipts/{receipt_id}/source")
    assert source.status_code == 200
    assert source.content.startswith(b"\xff\xd8") and source.content != RECEIPT
    store = documents_service().store
    assert (
        store.source(user_id=alice.scope().person_id, connection_id=receipt_id) == RECEIPT
    )
    before = dict(store.objects.objects)
    assert alice.get(f"/receipts/{receipt_id}/source").content == source.content
    assert store.objects.objects == before
    assert (source.headers["Cache-Control"], source.headers["Content-Type"]) == (
        "no-store",
        "image/jpeg",
    )
    assert source.headers["X-Content-Type-Options"] == "nosniff"
    from unittest.mock import patch

    from argus.domain.ingestion.documents.objects import SourceStorageUnavailable

    with patch.object(
        store.objects, "get", side_effect=SourceStorageUnavailable("unavailable")
    ):
        unavailable = alice.get(f"/receipts/{receipt_id}/source")
    assert unavailable.status_code == 503
    assert unavailable.json()["code"] == "document_storage_unavailable"

    account = alice.account()
    version = alice.resolve_receipt(
        receipt_id, alice.detail(receipt_id)["version"], account_id=account
    )
    expense_id = alice.confirm(receipt_id, version.json()["version"], "k").json()[
        "expense_id"
    ]
    calls = [
        bob.get(f"/receipts/{receipt_id}"),
        bob.get(f"/receipts/{receipt_id}/source"),
        bob.post(f"/receipts/{receipt_id}/read", {"completion_cursor": "0" * 64}),
        bob.confirm(receipt_id, 1, "bob"),
        bob.post(f"/receipts/{receipt_id}/prepare", **{"X-Extraction-Consent": "true"}),
    ]
    assert [(r.status_code, r.json()["code"]) for r in calls] == [
        (404, "receipt_not_found")
    ] * 5
    assert bob.get("/receipts", view="all").json() == {
        "items": [],
        "activity": {
            "reading_count": 0,
            "unread_count": 0,
            "presentation": "none",
            "pending_review_count": 0,
            "bandeja_listo_count": 0,
            "bandeja_attention_count": 0,
            "ready_to_review_count": 0,
            "por_igualar_count": None,
            "confirmed_count": 0,
            "dismissed_count": 0,
            "bandeja_eliminados_count": 0,
        },
        "due_at": None,
    }
    window = {"from": receipt_date(), "to": receipt_date()}
    assert bob.get("/expenses", **window).json() == {"items": []}
    assert [e["id"] for e in alice.get("/expenses", **window).json()["items"]] == [
        expense_id
    ]


def test_a_multi_row_csv_waits_for_attention_with_every_row_kept(
    alice: Owner, stub: ReceiptStub
) -> None:
    """A spreadsheet is not one receipt: it is set aside, and its rows stay as evidence."""
    stub.rows = [
        receipt_purchase(),
        {**receipt_purchase(), "row": 2, "amount": "100.00", "merchant": "COLMADO DON JOSE"},
    ]
    rows = b"date,amount,merchant\n2026-10-06,3450.00,Ferreteria\n2026-10-06,100.00,Colmado\n"
    uploaded = alice.upload(content=rows, name="gastos.csv", media_type="text/csv")
    assert uploaded.status_code == 200, uploaded.text
    receipt_id = uploaded.json()["id"]
    detail = alice.detail(receipt_id)
    assert (detail["status"], detail["attention"], detail["media_type"]) == (
        "needs_attention",
        "several_purchases",
        "text/csv",
    )
    assert detail["filename"] == "gastos.csv"
    scope = alice.scope()
    batch = documents_service().store.get(
        user_id=scope.person_id, connection_id=receipt_id
    )
    # Nothing becomes a candidate purchase; every read row stays in the saved batch.
    assert batch.candidates == ()
    assert [row.amount for row in batch.observations] == ["3450.00", "100.00"]
    assert "receipt_purchase_ambiguous" in {issue.code for issue in batch.issues}
    source = alice.get(f"/receipts/{receipt_id}/source")
    assert source.status_code == 200
    assert source.content == rows
    assert alice.get(
        "/expenses", **{"from": receipt_date(), "to": receipt_date()}
    ).json() == {"items": []}


def test_upload_header_does_not_enable_business_reading(alice, stub):
    response = alice.client.post(
        BASE + "/receipts",
        content=RECEIPT,
        headers={
            **alice.auth,
            "Content-Type": "image/png",
            "Idempotency-Key": str(uuid4()),
            "X-Extraction-Consent": "true",
        },
    )
    assert response.status_code == 200
    assert response.json()["activity"]["state"] == "saved_unread"
    assert stub.calls == []
    assert alice.reading_status()["enabled"] is False


def test_owner_enabling_reads_backlog_once_and_disabling_stops_new_reads(alice, stub):
    saved = alice.upload(consent=False).json()
    assert alice.get("/receipt-activity").json()["unread_count"] == 1
    shown = alice.reading_status()
    body = {
        "enabled": True,
        "scope_version": SCOPE_VERSION,
        "disclosure_token": shown["disclosure_token"],
    }
    assert alice.post("/receipt-reading", body).status_code == 200
    assert alice.detail(saved["id"])["activity"]["state"] == "ready"
    assert len(stub.calls) == 1
    assert alice.post("/receipt-reading", body).status_code == 200
    assert len(stub.calls) == 1
    assert (
        alice.post("/receipt-reading", {"enabled": False, "scope_version": SCOPE_VERSION}).status_code
        == 200
    )
    second = alice.upload(content=RECEIPT + b"another", consent=False).json()
    assert second["activity"]["state"] == "saved_unread"
    assert len(stub.calls) == 1


def test_opening_a_saved_receipt_acknowledges_only_the_content_opened(
    alice: Owner, faker: Faker
) -> None:
    filename = faker.file_name(extension="png")
    receipt_id = alice.upload(consent=False, name=filename).json()["id"]
    path = f"/receipts/{receipt_id}/read"
    saved = alice.detail(receipt_id)["activity"]
    assert saved["state"] == "saved_unread" and saved["unread"]
    assert saved["completion_cursor"]
    assert alice.get("/receipt-activity").json()["unread_count"] == 1
    response = alice.post(path, {"completion_cursor": saved["completion_cursor"]})
    assert response.status_code == 200, response.text
    assert response.json() == {**saved, "unread": False}
    assert alice.detail(receipt_id)["activity"] == response.json()
    assert alice.get("/receipt-activity").json()["unread_count"] == 0

    assert alice.reading(True).status_code == 200
    ready = alice.detail(receipt_id)["activity"]
    assert ready["state"] == "ready" and ready["unread"]
    assert ready["completion_cursor"] != saved["completion_cursor"]
    stale = alice.post(path, {"completion_cursor": saved["completion_cursor"]})
    assert stale.json() == ready
    assert alice.get("/receipt-activity").json()["unread_count"] == 1
    reopened = alice.post(path, {"completion_cursor": ready["completion_cursor"]})
    assert reopened.json() == {**ready, "unread": False}
    assert alice.get("/receipt-activity").json()["unread_count"] == 0


def test_receipt_list_and_detail_share_cursor_and_ack_does_not_record_money(alice):
    rid = prepared(alice)
    detail = alice.detail(rid)
    listed = next(
        row for row in alice.get("/receipts").json()["items"] if row["id"] == rid
    )
    assert (
        listed["activity"]["completion_cursor"] == detail["activity"]["completion_cursor"]
    )
    before = alice.get("/expenses", **{"from": receipt_date(), "to": receipt_date()}).json()
    ack = alice.post(
        f"/receipts/{rid}/read",
        {"completion_cursor": detail["activity"]["completion_cursor"]},
    )
    assert ack.status_code == 200, ack.text
    assert ack.json()["unread"] is False
    assert (
        alice.get("/expenses", **{"from": receipt_date(), "to": receipt_date()}).json()
        == before
    )


def test_missing_source_does_not_strand_other_unread_receipts(alice, stub):
    first = alice.upload(consent=False).json()
    second = alice.upload(content=RECEIPT + b"second", consent=False).json()
    documents = documents_service()
    draft = documents.store.draft(
        user_id=alice.scope().person_id, connection_id=first["id"]
    )
    documents._update(alice.scope().person_id, draft, source_available=False)
    shown = alice.reading_status()
    enabled = alice.post(
        "/receipt-reading",
        {
            "enabled": True,
            "scope_version": SCOPE_VERSION,
            "disclosure_token": shown["disclosure_token"],
        },
    )
    assert enabled.status_code == 200, enabled.text
    assert alice.detail(second["id"])["activity"]["state"] in ("ready", "read_failed")
    assert len(stub.calls) == 1
    assert alice.detail(first["id"])["activity"]["state"] == "saved_unread"


@pytest.mark.parametrize("change", ["disconnect", "delete"])
def test_source_rechecks_connection_after_image_conversion(
    alice: Owner, monkeypatch, change
):
    from datetime import datetime, timezone

    from argus.domain.ingestion.documents import rebuilt

    receipt_id = prepared(alice)
    service = documents_service()
    owner = alice.scope().person_id
    real = rebuilt.ensure_rebuilt_image

    def changing(**kwargs):
        copy = real(**kwargs)
        if change == "disconnect":
            service.hub.connections.disconnect(
                user_id=owner, connection_id=receipt_id, now=datetime.now(timezone.utc)
            )
        else:
            service.store.forget(user_id=owner, connection_id=receipt_id)
        return copy

    monkeypatch.setattr(rebuilt, "ensure_rebuilt_image", changing)
    response = alice.get(f"/receipts/{receipt_id}/source")
    assert response.status_code == (410 if change == "disconnect" else 422)
    assert not response.content.startswith(b"\xff\xd8")


@pytest.mark.parametrize("path", ["source", "preview"])
def test_opening_an_image_downloads_its_stored_copy_once(
    alice: Owner, monkeypatch, path
):
    receipt_id = prepared(alice)
    first = alice.get(f"/receipts/{receipt_id}/{path}")
    objects = documents_service().store.objects
    get, asked = objects.get, []

    def counted(name):
        asked.append(name.split("/")[0])
        return get(name)

    monkeypatch.setattr(objects, "get", counted)
    again = alice.get(f"/receipts/{receipt_id}/{path}")
    assert (first.status_code, again.status_code) == (200, 200)
    assert again.content == first.content
    assert asked == ["rebuilt"]


def test_an_image_that_cannot_be_opened_is_judged_once_and_says_so(
    alice: Owner, monkeypatch
):
    from argus.domain.ingestion.documents import rebuilt

    produce, started = rebuilt.rebuild_image, []

    def counted(content, media_type):
        started.append(media_type)
        return produce(content, media_type)

    monkeypatch.setattr(rebuilt, "rebuild_image", counted)
    cut_short = alice.upload(content=RECEIPT[: len(RECEIPT) // 2], consent=False)
    assert cut_short.status_code == 200, cut_short.text
    receipt_id = cut_short.json()["id"]
    for path in ("preview", "source", "preview"):
        refused = alice.get(f"/receipts/{receipt_id}/{path}")
        assert refused.status_code == 422, refused.text
        assert refused.json()["code"] == "document_source_unavailable"
    assert started == ["image/png"]
    shown = alice.detail(receipt_id)
    assert (shown["status"], shown["attention"]) == ("needs_attention", "unreadable")
    assert shown["preparable"] is False and shown["enterable"] is True


@pytest.mark.parametrize(
    "media_type",
    [
        "application/pdf",
        "text/plain",
        "text/csv",
        "application/xml",
        "text/xml",
        "message/rfc822",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ],
)
def test_nonimage_source_download_keeps_exact_bytes_without_image_producer(
    alice: Owner, monkeypatch, media_type
):
    from argus.domain.ingestion.documents import rebuilt

    def forbidden(**_kwargs):
        pytest.fail("non-image source must not invoke an image producer")

    # The helper is allowed to classify the draft; decoding is not.
    monkeypatch.setattr(rebuilt, "rebuild_image", forbidden)
    from tests.ingestion.test_document_flat_files import workbook

    fixtures = Path(__file__).parents[1] / "document_extraction_fixtures"
    content = {
        "application/pdf": (fixtures / "hotel-ecf.pdf").read_bytes(),
        "application/xml": (fixtures / "hotel-ecf.xml").read_bytes(),
        "text/xml": (fixtures / "hotel-ecf.xml").read_bytes(),
        "message/rfc822": (fixtures / "hotel-ecf.eml").read_bytes(),
        "text/plain": b"Paid 850 pesos\n",
        "text/csv": b"date,amount\n2026-10-01,850\n",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": workbook(),
    }[media_type]
    saved = alice.upload(content=content, media_type=media_type, consent=False)
    assert saved.status_code == 200, saved.text
    source = alice.get(f"/receipts/{saved.json()['id']}/source")
    assert source.status_code == 200
    assert source.content == content
    assert source.headers["content-type"].split(";")[0] == media_type
    assert source.headers["cache-control"] == "no-store"
    assert source.headers["x-content-type-options"] == "nosniff"
    assert source.headers["content-disposition"].startswith("attachment;")
    assert len(documents_service().store.objects.objects) == 1


def test_consent_is_kept_per_person_and_wording(biz: TestClient) -> None:
    alice = Owner(biz, ALICE)
    wording = {"version": "0123456789abcdef"}
    assert alice.get("/consent", **wording).json()["accepted_at"] is None
    before = biz.post(f"{BASE}/consent", json=wording, headers=alice.auth)
    assert (before.status_code, before.json()["code"]) == (404, "business_space_missing")
    started(alice)
    first = biz.post(f"{BASE}/consent", json=wording, headers=alice.auth).json()
    again = biz.post(f"{BASE}/consent", json=wording, headers=alice.auth).json()
    assert first["accepted_at"] and again == first
    assert alice.get("/consent", **wording).json() == first
    assert Owner(biz, BOB).get("/consent", **wording).json()["accepted_at"] is None
    assert alice.get("/consent", version="fedcba9876543210").json()["accepted_at"] is None
