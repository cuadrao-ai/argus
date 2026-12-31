"""The default-off creation route is hidden even without a session."""

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from argus.api import business_drafts, business_receipt_activity
from argus.domain.business.actions import dossier, listos, sources
from argus.domain.business.authority import ActionError
from argus.domain.business.contracts.facts import (
    BusinessFacts,
    BusinessResolution,
    ReadPurchase,
)
from argus.domain.business.receipts import draft_row
from argus.domain.ingestion.documents.models import (
    ReceiptDetails,
    ReceiptDocumentEvidence,
)
from fastapi.testclient import TestClient

SWITCH = "CUADRAO_BUSINESS_RECEIPT_DOCUMENTS_ENABLED"


def test_an_attachment_proof_cannot_move_a_source_or_bypass_a_legacy_claim():
    source, owner, space, legacy = [uuid4() for _ in range(4)]
    statements = []

    def rows(query, args):
        statements.append((query, args))
        if query.startswith("select id "):
            return [{"id": source}]
        if query.startswith("select distinct e.id"):
            return [{"draft_id": str(legacy)}]
        return []

    tx = SimpleNamespace(
        context=SimpleNamespace(owner_id=owner, actor=SimpleNamespace(space_id=space)),
        rows=rows,
    )
    proof = sources.prove_attachment(tx, (source,))
    assert [args for _, args in statements] == [(space, [source]), ([source], space, owner)]
    other_space = SimpleNamespace(context=SimpleNamespace(actor=SimpleNamespace(space_id=uuid4())))
    for target, ids in ((other_space, (source,)), (tx, (uuid4(),))):
        with pytest.raises(ActionError) as refused:
            sources.attach(target, str(legacy), ids, proof)
        assert refused.value.code == "business_record_not_found"
    with pytest.raises(ActionError) as refused:
        sources.attach(tx, str(uuid4()), (source,), proof)
    assert refused.value.code == "business_legacy_conversion_unsupported"
    assert len(statements) == 2
    sources.attach(tx, str(legacy), (source,), proof)
    assert statements[-1][0].startswith("insert into public.business_draft_sources")


def test_create_documents_is_off_and_uses_no_store(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(SWITCH, raising=False)

    response = client.post(
        f"/api/v1/business/drafts/{uuid4()}/create-documents",
        json={"version": 1, "document_indexes": [1]},
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert response.status_code == 404
    assert response.json()["code"] == "business_record_not_found"
    assert response.headers["cache-control"] == "no-store"


def test_create_documents_does_not_read_anonymous_writes(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(SWITCH, "true")
    response = client.post(
        f"/api/v1/business/drafts/{uuid4()}/create-documents",
        json={"version": 1, "document_indexes": [1]},
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert response.status_code in (401, 403)



def test_seen_for_a_receipt_opens_no_extra_transaction_when_receipt_documents_are_off(monkeypatch):
    monkeypatch.delenv(SWITCH, raising=False)
    store = object.__new__(business_drafts.GrantImportStore)
    store.authority = store.context = None
    context = SimpleNamespace(service=SimpleNamespace(imports=SimpleNamespace(store=store)))

    def unexpected_read(*_):
        pytest.fail("The ordinary receipt ID does not require another grant read")

    monkeypatch.setattr(business_drafts, "reading", unexpected_read)
    record_id = str(uuid4())
    assert business_drafts.seen_receipt_id(context, record_id) == record_id



@pytest.mark.parametrize("converted", [False, True])
def test_parent_receipt_only_offers_its_own_actions(monkeypatch, converted):
    upload, parent, child = [uuid4() for _ in range(3)]
    now = datetime.now(timezone.utc)
    base = dict(
        id=str(upload), status="review_ready", received_at=now, updated_at=now, version=1,
        preparable=True, enterable=True, personal=True,
    )
    resolution = {"business": BusinessResolution(facts=BusinessFacts()).model_dump(mode="json")}
    parent_row = dict(
        id=parent, state="open", document_parent=True, document_count=2,
        resolution=resolution, activity_id=None, marks={"personal": False},
        attention=None, updated_at=now, version=1, connection_id=upload,
    )
    child_row = dict(
        parent_row, id=child, parent_draft_id=parent, document_index=1,
        document_parent=False,
    )
    monkeypatch.setattr(
        business_drafts, "linked_drafts",
        lambda *_, **kwargs: {str(upload): [parent_row, child_row] if converted else [parent_row]},
    )

    def projected(context, views, **_):
        rows, drafts = business_drafts.overlaid(None, views)
        return business_receipt_activity._project(
            rows, {str(upload): {"draft": base}, str(child): {"draft": base}}, now, drafts, {},
        )

    monkeypatch.setattr(business_receipt_activity, "project", projected)
    context = SimpleNamespace(
        record_context=SimpleNamespace(capabilities=("prepare", "approve")),
        service=SimpleNamespace(imports=SimpleNamespace(
            store=object.__new__(business_drafts.GrantImportStore),
        )),
    )
    result = business_drafts.bridged(context, [base])
    shown = next(item for item in result if item["id"] == str(upload))
    assert "_document_parent" not in shown
    assert "source_receipt_id" not in shown
    actions = (
        "personal_editable", "document_type_editable", "enterable",
        "preparable", "join_available", "restore_available",
    )
    assert not any(shown.get(key) for key in actions)
    assert shown["delete_available"] is (not converted)
    if converted:
        created = next(item for item in result if item["id"] == str(child))
        assert created["source_receipt_id"] == str(upload)
        assert (
            shown["status"], shown["attention"], shown["error_code"], shown["bandeja_group"],
        ) == (None, None, None, None)
    else:
        assert shown["status"] == "needs_attention"
        assert shown["bandeja_group"]["reason"] == "several_purchases"


def test_parent_list_drops_a_duplicate_whose_other_document_is_gone(monkeypatch):
    parent, child, other = (str(uuid4()) for _ in range(3))
    resolution = {"business": BusinessResolution(facts=BusinessFacts()).model_dump(mode="json")}
    child_event = SimpleNamespace(
        id=child, state="open", resolution=resolution,
        attention="possible_duplicate", possible_duplicates=(other,),
    )
    tx = SimpleNamespace(imports=SimpleNamespace(
        events_of=lambda _, ids, __: [child_event] if child in ids else [],
    ))
    monkeypatch.setattr(dossier.document_evidence, "creations", lambda *_: {1: UUID(child)})
    monkeypatch.setattr(dossier.document_evidence, "create_available", lambda *_, **__: False)
    monkeypatch.setattr(dossier, "draft_arrivals", lambda *_: {})
    monkeypatch.setattr(listos, "bandeja_draft_standings", lambda *_, **__: {})
    document = ReceiptDocumentEvidence(
        page=1, receipt=ReceiptDetails(total="1.500,00", currency=" usd "),
    )
    source = SimpleNamespace(read=SimpleNamespace(receipt_documents=[document]))
    result = dossier._document_list(tx, SimpleNamespace(id=parent, state="open"), source)
    [entry] = result.documents
    assert entry.bandeja_group.reason == "check_details"
    assert (entry.amount, entry.currency) == ("1500.00", "USD")



@pytest.mark.parametrize("state", ["open", "accepted"])
def test_legacy_purchases_keep_evidence_without_the_receipt_document_reason(monkeypatch, state):
    read = BusinessResolution(
        facts=BusinessFacts(), read_total="170.00",
        read_purchases=(
            ReadPurchase(index=1, amount="100.00"),
            ReadPurchase(index=2, amount="70.00"),
        ),
    )
    old = SimpleNamespace(state=state, resolution={"business": read.model_dump(mode="json")})
    monkeypatch.delenv(SWITCH, raising=False)
    assert draft_row(old, duplicate=False)["attention"] == "several_purchases"

    monkeypatch.setenv(SWITCH, "true")
    shown = draft_row(old, duplicate=False)
    assert shown["attention"] == "check_details"
    assert shown["status"] == ("needs_attention" if state == "open" else "confirmed")
    assert shown["error_code"] == (
        "receipt_candidate_ambiguous" if state == "open" else "purchases_unrecorded"
    )
    assert read.unrecorded_purchases() == 2
    if state == "open":
        parent = draft_row(old, duplicate=False, document_parent=True)
        assert parent["attention"] == "several_purchases"
