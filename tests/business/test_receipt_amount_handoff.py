"""Model amount text reaches a saved draft through the receipt amount owner."""

from decimal import Decimal

import pytest
from argus.domain.business.receipt_amounts import read_amount
from argus.domain.ingestion.documents.models import DocumentDraft

from tests.business.receipt_stub import receipt_details, receipt_purchase
from tests.business.test_amount_due_review import _prepare, _stored
from tests.test_business_attachment_preparation import checked  # noqa: F401


@pytest.mark.parametrize("field", ["itbis", "subtotal", "service", "tip", "discount"])
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("1,180.00", None),
        ("0538.50", "538.5"),
        ("garbage", None),
        ("0.00", "0"),
        ("100.00", "100"),
        ("-100.00", None),
        (None, None),
    ],
)
def test_model_amount_handoff_saves_a_reviewable_draft(
    checked, monkeypatch, field, raw, expected  # noqa: F811
):
    _, _, _, row = checked
    draft = DocumentDraft.model_validate(row["draft"])
    receipt = {**receipt_details(draft.created_at), "service": None, "tip": None, field: raw}
    batch = _stored(draft, [receipt_purchase(draft.created_at)], receipt=receipt)
    original = batch.model_dump_json()

    # Pin the owner's actual behavior, including its rejection of separators.
    assert read_amount(raw) == expected
    result, resolution, saved = _prepare(checked, monkeypatch, batch, draft)

    assert result.outcome == "applied"
    assert str(result.draft_id) == saved.id
    assert saved.state == "open"
    facts = resolution.facts
    fact = (
        facts.fiscal.itbis
        if field == "itbis"
        else (
            facts.net_amount
            if field == "subtotal"
            else facts.discount if field == "discount" else facts.legal_tip
        )
    )
    assert fact.state == ("unknown" if expected is None else "known")
    assert fact.value == expected
    if raw == "0538.50":
        assert Decimal(fact.value) == Decimal("538.50")
    assert fact.origin == "extracted"
    assert fact.verified is False
    assert fact.source_ids == facts.amount.source_ids
    assert fact.source_ids
    assert batch.model_dump_json() == original
    assert getattr(batch.receipt, field) == raw


LABOR = {"id": "1", "description": "Mano de obra", "total": "300.00", "kind": "service", "itbis_rate": "18"}
PARTS = {"id": "2", "description": "Pastillas de freno", "total": "600.00", "kind": "good", "itbis_rate": "18"}


@pytest.mark.parametrize(
    ("items", "expected"),
    [
        (
            [LABOR, PARTS],
            [
                {"kind": "service", "amount": "300", "itbis_rate": "18"},
                {"kind": "good", "amount": "600", "itbis_rate": "18"},
            ],
        ),
        ([LABOR, {**PARTS, "kind": None}], None),
        ([{**LABOR, "kind": "good"}, PARTS], None),
        ([LABOR, {**PARTS, "total": "6,00.00"}], None),
    ],
    ids=["goods and services", "one unlabeled line", "one kind", "an unreadable line amount"],
)
def test_read_lines_reach_a_saved_draft_only_when_they_can_split_it(
    checked, monkeypatch, items, expected  # noqa: F811
):
    _, _, _, row = checked
    draft = DocumentDraft.model_validate(row["draft"])
    receipt = {**receipt_details(draft.created_at), "items": items}
    batch = _stored(draft, [receipt_purchase(draft.created_at)], receipt=receipt)

    result, resolution, _ = _prepare(checked, monkeypatch, batch, draft)

    assert result.outcome == "applied"
    lines = resolution.facts.lines
    if expected is None:
        assert (lines.state, lines.value, lines.origin) == ("unknown", None, "extracted")
    else:
        assert [line.model_dump() for line in lines.value] == expected
        assert (lines.origin, lines.verified) == ("extracted", False)
        assert lines.source_ids == resolution.facts.amount.source_ids
    assert [item.kind for item in batch.receipt.items] == [item["kind"] for item in items]


def test_every_fact_a_read_gives_a_new_draft_reaches_an_existing_blank_one(
    checked, monkeypatch  # noqa: F811
):
    """A read fills an existing draft's unknown facts with all it would give a
    new draft: no fact the read states is dropped on the way."""

    from unittest.mock import Mock
    from uuid import uuid4

    from argus.domain.business.actions import mutations, sources
    from argus.domain.business.contracts.actions import ExistingDraft
    from argus.domain.business.contracts.facts import BusinessFacts

    _, tx, binding, row = checked
    draft = DocumentDraft.model_validate(row["draft"])
    receipt = {
        **receipt_details(draft.created_at),
        "items": [LABOR, PARTS],
        "subtotal": "900.00",
        "discount": "10.00",
        "tip": "25.00",
        "service": None,
    }
    batch = _stored(draft, [receipt_purchase(draft.created_at)], receipt=receipt)
    event = mutations.new_candidate(str(binding.owner_id), draft.created_at)
    source_id = uuid4()
    monkeypatch.setattr(sources, "record_source", lambda *args: source_id)
    monkeypatch.setattr(mutations, "new_candidate", lambda *args: event)
    monkeypatch.setattr(mutations, "event_at", lambda *args: event)
    monkeypatch.setattr(mutations, "facts_of", lambda *args: BusinessFacts())
    save = Mock()
    monkeypatch.setattr(mutations, "save_revision", save)
    tx.rows = Mock(return_value=[{"business_rnc": None}])
    tx.context = Mock(actor=Mock(space_id=binding.space_id))

    mutations.prepare_attachment(tx, None, batch, draft, binding.actor)
    new = save.call_args.args[3]
    target = ExistingDraft(draft_id=event.id, version=1)
    mutations.prepare_attachment(tx, target, batch, draft, binding.actor)
    filled = save.call_args.args[3]

    stated = {
        name for name in BusinessFacts.model_fields
        if name != "fiscal" and getattr(new, name).state == "known"
    }
    assert {"amount", "net_amount", "discount", "legal_tip", "lines"} <= stated
    assert {name: getattr(filled, name) for name in stated} == {
        name: getattr(new, name) for name in stated
    }
    assert filled.fiscal == new.fiscal
