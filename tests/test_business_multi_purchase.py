"""A read with several purchases, or one it cannot settle, still becomes one
draft a person can finish: shared facts known, the amount left open, and
every read purchase kept on the draft as evidence. Never a refusal. A read
with no total keeps every other fact it read."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from argus.domain.business.actions import dossier, listos, mutations, sources
from argus.domain.business.authority import ActionError
from argus.domain.business.bandeja_group import listo_gaps
from argus.domain.business.contracts.checks import DgiiQr
from argus.domain.business.contracts.facts import (
    BusinessFacts,
    BusinessResolution,
    Known,
    Unknown,
)
from argus.domain.business.fact_blockers import blockers
from argus.domain.business.review_flags import review_flags
from argus.domain.ingestion.documents.dgii_qr import parse_dgii_url
from argus.domain.ingestion.documents.extractor import batch_from_result
from argus.domain.ingestion.documents.models import (
    DocumentDraft,
    ExtractionBatch,
    ExtractionResult,
)
from argus.llm.local_reader_fixtures import purchase

from tests.business.test_venta import _draft
from tests.dgii_qr_support import URL
from tests.tax_id_support import business_rnc
from tests.test_business_attachment_preparation import checked  # noqa: F401


def _row(amount: str, merchant: str, occurred_on: str, **extra) -> dict:  # noqa: ANN003
    return {
        "page": 1,
        "row": 0,
        "evidence": "transaction",
        "amount": amount,
        "currency": "DOP",
        "occurred_on": occurred_on,
        "direction": "outflow",
        "kind_hint": "expense",
        "merchant": merchant,
        **extra,
    }


def _batch(draft: DocumentDraft, rows: list[dict], total: str) -> ExtractionBatch:
    """What the real projection delivers for this read; nothing hand-built."""

    result = ExtractionResult.model_validate(
        dict(
            complete=True,
            readable=True,
            pages_read=[1],
            observations=[{**row, "row": index} for index, row in enumerate(rows, 1)],
            receipt=dict(payment_status="paid", total=total, currency="DOP"),
        )
    )
    return batch_from_result(
        result, draft.sha256, draft.connection_id, draft.created_at, 1
    )


def _prepared(checked, monkeypatch, batch):  # noqa: ANN001, F811
    _, tx, binding, row = checked
    draft = DocumentDraft.model_validate(row["draft"])
    event = mutations.new_candidate(str(binding.owner_id), draft.created_at)
    monkeypatch.setattr(sources, "record_source", lambda *args: uuid4())
    monkeypatch.setattr(sources, "attach", lambda *args: None)
    monkeypatch.setattr(mutations, "validate_facts", lambda *args: None)
    tx.imports = Mock()
    tx.rows = Mock(return_value=[{"business_rnc": None}])
    tx.context = Mock(actor=Mock(space_id=binding.space_id))
    monkeypatch.setattr(mutations, "new_candidate", lambda *args: event)
    result = mutations.prepare_attachment(tx, None, batch, draft, binding.actor)
    saved = tx.imports.put_event.call_args.args[0]
    return result, BusinessResolution.model_validate(saved.resolution["business"]), draft


def test_two_purchases_become_one_open_draft_with_both_kept(checked, monkeypatch) -> None:  # noqa: ANN001, F811
    _, _, _, row = checked
    draft = DocumentDraft.model_validate(row["draft"])
    batch = _batch(
        draft,
        [
            _row("245.00", "Colmado La Esquina", "2026-10-11"),
            _row("95.00", "Colmado La Esquina", "2026-10-11"),
        ],
        "340.00",
    )
    assert batch.candidates == ()  # the projection keeps only the rows
    result, resolution, _ = _prepared(checked, monkeypatch, batch)
    assert result.outcome == "applied"
    facts = resolution.facts
    assert facts.amount.state == "unknown"
    assert (
        facts.counterparty.value,
        facts.occurred_on.value.isoformat(),
        facts.currency.value,
    ) == (
        "Colmado La Esquina",
        "2026-10-11",
        "DOP",
    )
    assert [
        (p.index, Decimal(p.amount), p.merchant) for p in resolution.read_purchases
    ] == [
        (1, Decimal("245"), "Colmado La Esquina"),
        (2, Decimal("95"), "Colmado La Esquina"),
    ]
    assert resolution.read_total == "340.00"
    assert resolution.unrecorded_purchases() == 2


def test_three_purchases_are_all_kept_and_all_unrecorded(checked, monkeypatch) -> None:  # noqa: ANN001, F811
    _, _, _, row = checked
    draft = DocumentDraft.model_validate(row["draft"])
    batch = _batch(
        draft,
        [
            _row(amount, "Colmado", "2026-10-11")
            for amount in ("100.00", "200.00", "40.00")
        ],
        "340.00",
    )
    _, resolution, _ = _prepared(checked, monkeypatch, batch)
    assert [p.index for p in resolution.read_purchases] == [1, 2, 3]
    assert (resolution.read_total, resolution.unrecorded_purchases()) == ("340.00", 3)


def test_a_receipt_total_with_no_purchase_row_is_an_unverified_draft(
    checked,  # noqa: F811
    monkeypatch,  # noqa: ANN001
) -> None:
    from argus.domain.business.receipts import read_attention
    from argus.domain.ingestion.reconcile.model import ImportEvent

    _, _, _, row = checked
    draft = DocumentDraft.model_validate(row["draft"])
    _, resolution, _ = _prepared(checked, monkeypatch, _batch(draft, [], "340.00"))
    assert resolution.read_purchases == ()
    assert resolution.facts.amount.state == "known"
    assert resolution.facts.amount.verified is False
    assert Decimal(resolution.facts.amount.value) == Decimal("340.00")
    event = Mock(
        spec=ImportEvent,
        state="open",
        resolution={"business": resolution.model_dump(mode="json")},
    )
    assert read_attention(event) == {}


def test_only_a_known_kind_reaches_the_consensus(checked, monkeypatch) -> None:  # noqa: ANN001, F811
    _, _, _, row = checked
    draft = DocumentDraft.model_validate(row["draft"])

    def batch(*hints: str) -> ExtractionBatch:
        return _batch(
            draft,
            [_row("10.00", "Colmado", "2026-10-11", kind_hint=hint) for hint in hints],
            "20.00",
        )

    _, agreed, _ = _prepared(checked, monkeypatch, batch("expense", "expense"))
    assert agreed.facts.kind.value == "expense"
    _, mixed, _ = _prepared(checked, monkeypatch, batch("expense", "fee"))
    assert mixed.facts.kind.state == "unknown"
    assert [p.kind_hint for p in mixed.read_purchases] == ["expense", None]


def test_the_remainder_follows_the_recorded_amount_until_settled() -> None:
    from argus.domain.business.contracts.facts import BusinessFacts, ReadPurchase

    read = tuple(
        ReadPurchase(index=i, amount=a) for i, a in ((1, "245.00"), (2, "95.00"))
    )
    facts = BusinessFacts().model_dump(mode="json")
    open_draft = BusinessResolution(facts=BusinessFacts(), read_purchases=read)
    assert open_draft.unrecorded_purchases() == 2
    facts["amount"] = {
        "state": "known",
        "value": "245",
        "origin": "member_set",
        "verified": False,
        "source_ids": [str(uuid4())],
    }
    recorded = BusinessResolution(
        facts=BusinessFacts.model_validate(facts), read_purchases=read
    )
    assert recorded.unrecorded_purchases() == 1
    assert (
        recorded.model_copy(update={"remainder_settled": True}).unrecorded_purchases()
        == 0
    )


def test_a_later_revision_keeps_the_read_total_and_purchases(
    checked,  # noqa: F811
    monkeypatch,  # noqa: ANN001
) -> None:
    _, tx, binding, row = checked
    draft = DocumentDraft.model_validate(row["draft"])
    batch = _batch(
        draft,
        [_row("245.00", "Colmado", "2026-10-11"), _row("95.00", "Colmado", "2026-10-11")],
        "340.00",
    )
    _, resolution, _ = _prepared(checked, monkeypatch, batch)
    saved = tx.imports.put_event.call_args.args[0]
    mutations.save_revision(
        tx, saved, resolution.facts, resolution.facts, (), binding.actor, None
    )
    again = BusinessResolution.model_validate(
        tx.imports.put_event.call_args.args[0].resolution["business"]
    )
    assert (again.read_total, len(again.read_purchases)) == ("340.00", 2)


def test_purchases_that_disagree_leave_those_facts_open(checked, monkeypatch) -> None:  # noqa: ANN001, F811
    _, _, _, row = checked
    draft = DocumentDraft.model_validate(row["draft"])
    batch = _batch(
        draft,
        [
            _row("245.00", "Colmado", "2026-10-11"),
            _row("95.00", "Farmacia", "2026-10-12", uncertain=["merchant"]),
        ],
        "340.00",
    )
    _, resolution, _ = _prepared(checked, monkeypatch, batch)
    facts = resolution.facts
    assert (facts.amount.state, facts.counterparty.state, facts.occurred_on.state) == (
        "unknown",
    ) * 3
    assert facts.currency.value == "DOP"
    assert len(resolution.read_purchases) == 2


def test_an_ambiguous_single_read_keeps_its_purchase_as_evidence(
    checked,  # noqa: F811
    monkeypatch,  # noqa: ANN001
) -> None:
    _, _, _, row = checked
    draft = DocumentDraft.model_validate(row["draft"])
    # The receipt total disagrees with the one purchase: the projection marks it.
    batch = _batch(draft, [_row("3000.00", "Ferretería", "2026-10-10")], "3200.00")
    assert batch.candidates == ()
    _, resolution, _ = _prepared(checked, monkeypatch, batch)
    assert resolution.facts.amount.state == "unknown"
    assert resolution.facts.counterparty.value == "Ferretería"
    assert [Decimal(p.amount) for p in resolution.read_purchases] == [Decimal("3000")]


def test_a_single_clean_purchase_is_unchanged(checked, monkeypatch) -> None:  # noqa: ANN001, F811
    _, _, _, row = checked
    draft = DocumentDraft.model_validate(row["draft"])
    batch = _batch(draft, [_row("250.50", "Owner named shop", "2026-10-09")], "250.50")
    assert len(batch.candidates) == 1
    _, resolution, _ = _prepared(checked, monkeypatch, batch)
    assert resolution.facts.amount.value in ("250.50", "250.5")
    assert resolution.read_purchases == ()


def test_an_unreadable_read_is_still_refused_to_the_document_layer(
    checked,  # noqa: F811
    monkeypatch,  # noqa: ANN001
) -> None:
    batch = ExtractionBatch(complete=True, readable=False, candidates=(), receipt=None)
    with pytest.raises(ActionError, match="unreadable_document"):
        _prepared(checked, monkeypatch, batch)


def _projected(
    draft: DocumentDraft, *, qr: DgiiQr | None = None, **result: object
) -> ExtractionBatch:
    """The real projection of one synthetic read."""

    observations = result.get("observations")
    if isinstance(observations, list):
        result["observations"] = [
            {**row, "row": index} for index, row in enumerate(observations, 1)
        ]
    return batch_from_result(
        ExtractionResult.model_validate(
            {"complete": True, "readable": True, "pages_read": [1], **result}
        ),
        draft.sha256,
        draft.connection_id,
        draft.created_at,
        1,
        dgii_qr=qr,
    )


def test_a_due_notice_with_an_ncf_and_a_total_becomes_an_expense(
    checked,  # noqa: F811
    monkeypatch,  # noqa: ANN001
) -> None:
    _, _, _, row = checked
    draft = DocumentDraft.model_validate(row["draft"])
    notice = {
        **_row("80.00", "Servicios del Norte", "2026-10-01"),
        "evidence": "due_notice",
        "direction": "unknown",
        "kind_hint": "unknown",
    }
    bill = dict(
        merchant="Servicios del Norte",
        occurred_on="2026-10-01",
        currency="DOP",
        total="1500.00",
        ncf="B0100000001",
    )
    batch = _projected(draft, observations=[notice], receipt=bill)
    assert batch.candidates
    assert all(candidate.evidence != "transaction" for candidate in batch.candidates)
    _, resolution, _ = _prepared(checked, monkeypatch, batch)
    facts = resolution.facts
    assert (facts.kind.state, facts.kind.value) == ("known", "expense")
    assert Decimal(facts.amount.value) == Decimal("1500.00")
    assert (facts.fiscal.ncf.state, facts.fiscal.ncf.value) == ("known", "B0100000001")


def test_an_incomplete_ncf_bill_is_not_refused_before_the_draft(
    checked,  # noqa: F811
    monkeypatch,  # noqa: ANN001
) -> None:
    _, _, _, row = checked
    draft = DocumentDraft.model_validate(row["draft"])
    notice = {
        **_row("80.00", "Servicios del Norte", "2026-10-01"),
        "row": 1,
        "evidence": "statement_period",
        "direction": "unknown",
        "kind_hint": "unknown",
    }
    bill = dict(total="1500.00", currency="DOP", ncf="B0100000001")
    result = ExtractionResult.model_validate(
        dict(
            complete=False,
            readable=True,
            pages_read=[1],
            observations=[notice],
            receipt=bill,
        )
    )
    batch = batch_from_result(
        result, draft.sha256, draft.connection_id, draft.created_at, 1
    )
    _, resolution, _ = _prepared(checked, monkeypatch, batch)
    assert resolution.facts.kind.value == "expense"
    assert Decimal(resolution.facts.amount.value) == Decimal("1500.00")


@pytest.mark.parametrize(
    "receipt",
    [None, dict(total="42.00", currency="USD", merchant="Cuenta Demo")],
)
def test_a_priced_statement_becomes_an_unverified_review(
    checked,  # noqa: F811
    monkeypatch,  # noqa: ANN001
    receipt,  # noqa: ANN001
) -> None:
    _, _, _, row = checked
    draft = DocumentDraft.model_validate(row["draft"])
    statement = {
        **_row("42.00", "Cuenta Demo", "2026-10-02", currency="USD"),
        "evidence": "statement_period",
        "direction": "unknown",
        "kind_hint": "unknown",
    }
    batch = _projected(draft, observations=[statement], receipt=receipt)
    _, resolution, _ = _prepared(checked, monkeypatch, batch)
    assert resolution.facts.amount.state == "known"
    assert resolution.facts.amount.verified is False
    assert Decimal(resolution.facts.amount.value) == Decimal("42.00")
    if receipt is None:
        assert resolution.read_purchases == ()
    else:
        assert len(resolution.read_purchases) > 1


def test_an_unreadable_ncf_bill_stays_unreadable(
    checked,  # noqa: F811
    monkeypatch,  # noqa: ANN001
) -> None:
    from argus.domain.ingestion.documents.models import ReceiptDetails

    batch = ExtractionBatch(
        complete=True,
        readable=False,
        candidates=(),
        receipt=ReceiptDetails(ncf="B0100000001", total="1500.00", currency="DOP"),
    )
    with pytest.raises(ActionError, match="unreadable_document"):
        _prepared(checked, monkeypatch, batch)


def test_an_incomplete_receipt_with_a_total_and_no_ncf_stays_reviewable(
    checked,  # noqa: F811
    monkeypatch,  # noqa: ANN001
) -> None:
    _, _, _, row = checked
    draft = DocumentDraft.model_validate(row["draft"])
    purchase = {**_row("250.50", "Colmado La Esquina", "2026-10-09"), "row": 1}
    result = ExtractionResult.model_validate(
        dict(
            complete=False,
            readable=True,
            pages_read=[1],
            observations=[purchase],
            receipt=dict(total="250.50", currency="DOP", merchant="Colmado La Esquina"),
        )
    )
    batch = batch_from_result(
        result, draft.sha256, draft.connection_id, draft.created_at, 1
    )
    _, resolution, _ = _prepared(checked, monkeypatch, batch)
    assert resolution.facts.amount.state == "known"
    assert resolution.facts.amount.verified is False
    assert Decimal(resolution.facts.amount.value) == Decimal("250.50")


def test_a_single_read_with_an_uncertain_amount_is_not_labelled_no_purchase_found(
    checked,  # noqa: F811
    monkeypatch,  # noqa: ANN001
) -> None:
    from argus.domain.business.receipts import read_attention
    from argus.domain.ingestion.reconcile.model import ImportEvent

    _, _, _, row = checked
    draft = DocumentDraft.model_validate(row["draft"])
    batch = _batch(
        draft, [_row("250.50", "Colmado", "2026-10-11", uncertain=["amount"])], "250.50"
    )
    assert len(batch.candidates) == 1
    _, resolution, _ = _prepared(checked, monkeypatch, batch)
    # One purchase whose amount the read could not settle: no total is kept, the
    # amount is left to a person, and the receipt is not told nothing was read.
    assert (resolution.read_purchases, resolution.read_total) == ((), None)
    assert resolution.facts.amount.state == "unknown"
    event = Mock(
        spec=ImportEvent,
        state="open",
        resolution={"business": resolution.model_dump(mode="json")},
    )
    assert read_attention(event) == {}


def test_the_observation_reader_skips_what_the_projection_skips(
    checked,  # noqa: F811
    monkeypatch,  # noqa: ANN001
) -> None:
    _, _, _, row = checked
    draft = DocumentDraft.model_validate(row["draft"])
    rows = [
        _row("245.00", "Colmado", "2026-10-11"),
        _row("95.00", "Colmado", "2026-10-11"),
        {**_row("12,50", "Colmado", "2026-10-11"), "row": 3},  # not plain decimal text
    ]
    batch = _batch(draft, rows, "340.00")
    repeated = batch.model_copy(
        update={
            "observations": (*batch.observations, batch.observations[0])
        }  # same (page, row) twice
    )
    _, resolution, _ = _prepared(checked, monkeypatch, repeated)
    assert [(p.index, Decimal(p.amount)) for p in resolution.read_purchases] == [
        (1, Decimal("245")),
        (2, Decimal("95")),
    ]


OWN, SUPPLIER, CLIENT = business_rnc(), business_rnc(), business_rnc()
DAY, TOTAL = "2026-10-11", "3072.00"
#: One receipt of each kind of document, as it prints its two parties.
DOCUMENTS = {
    "purchase": dict(merchant="Ferretería La Esquina", rnc=SUPPLIER, ecf="E310000000011"),
    "sale": dict(
        merchant="El Negocio", rnc=OWN, ecf="E310000000012",
        buyer_name="Cliente Norte", buyer_rnc=CLIENT,
    ),
    "credit note": dict(merchant="Ferretería La Esquina", rnc=SUPPLIER, ecf="E340000000013"),
}
#: What a receipt prints besides its total.
PRINTED = {
    "nothing else": {},
    "item lines": dict(items=[dict(id="1", total="1850.00"), dict(id="2", total="1073.73")]),
    "amounts and mixed lines": dict(
        subtotal="2500.00", discount="100.00", itbis="432.00", service="240.00",
        items=[
            dict(id="1", kind="good", total="1500.00"),
            dict(id="2", kind="service", total="1000.00"),
        ],
    ),
}


def _read(
    printed: dict,
    total: str | None,
    source_id: UUID,
    *,
    before: BusinessFacts | None = None,
    qr: DgiiQr | None = None,
) -> tuple[ExtractionBatch, mutations.AttachmentProjection]:
    """One receipt as the reader returns it and the record it becomes: with its
    total and the purchase row at that total, or with neither."""

    draft = _draft()
    receipt = {
        "occurred_on": DAY, "payment_form": "01", "currency": None, **printed, "total": total,
    }
    batch = _projected(
        draft,
        qr=qr,
        complete=total is not None,
        observations=[purchase(receipt)] if total else [],
        receipt=receipt,
    )
    event = mutations.new_candidate(str(uuid4()), draft.created_at)
    return batch, mutations.project_read(
        event, before, source_id, batch, draft, read_tax_id=lambda: OWN
    )


def _gaps(read: mutations.AttachmentProjection) -> tuple[str, ...]:
    """What keeps the record of this read out of Listos."""

    resolution = BusinessResolution(
        document_type=read.document_type, facts=read.facts,
        read_purchases=read.purchases, read_total=read.total,
    )
    event = replace(
        mutations.new_candidate(str(uuid4()), _draft().created_at),
        resolution={"business": resolution.model_dump(mode="json")},
    )
    return listo_gaps(
        listos._standing(
            event, resolution, blocked=blockers(read.facts, ()),
            flags=review_flags(read.facts), read="finished", repeated=None,
            uploaded=None, business_tax_id=OWN,
        )
    )


def _suggested(
    monkeypatch: pytest.MonkeyPatch, batch: ExtractionBatch, read: mutations.AttachmentProjection
) -> dict:
    """The answers the dossier suggests for this record from its stored read."""

    stored = (uuid4(), batch.model_dump(mode="json"))
    monkeypatch.setattr(dossier, "newest_read", lambda *args, **kwargs: stored)
    monkeypatch.setattr(dossier, "last_choices", lambda *args: {})
    linked = dossier.review_sources(
        SimpleNamespace(), uuid4(), "open", read.facts, None, read.document_type
    )
    return linked.suggestions.model_dump(exclude_none=True)


@pytest.mark.parametrize("document", DOCUMENTS)
@pytest.mark.parametrize(
    "printed,currency",
    [
        ("nothing else", None),
        ("item lines", None),
        ("amounts and mixed lines", None),
        ("nothing else", "DOP"),
    ],
)
def test_a_read_with_no_total_keeps_every_other_fact_it_read(
    monkeypatch: pytest.MonkeyPatch, document: str, printed: str, currency: str | None
) -> None:
    """A read that names its currency and prices a line or an amount is not
    in the table: ``priced_amounts`` books that amount for review."""

    source_id = uuid4()
    receipt = {**DOCUMENTS[document], **PRINTED[printed], "currency": currency}
    (clear, with_total), (damaged, without) = (
        _read(receipt, total, source_id) for total in (TOTAL, None)
    )

    assert without.facts.amount.state == "unknown"
    assert without.facts.model_dump(exclude={"amount"}) == with_total.facts.model_dump(
        exclude={"amount"}
    )
    assert replace(without, facts=with_total.facts) == with_total
    assert set(_gaps(without)) == {*_gaps(with_total), "missing_amount"}
    suggested = _suggested(monkeypatch, damaged, without)
    assert suggested == _suggested(monkeypatch, clear, with_total)
    assert {answer["source"] for answer in suggested.values()} == {"receipt"}


def test_purchases_the_read_cannot_price_still_share_nothing() -> None:
    """Several purchases keep only what they share, with a receipt beside them too."""

    draft = _draft()
    batch = _projected(
        draft,
        observations=[
            _row("1,500.00", "Colmado", "2026-10-11"),
            _row("2,300.00", "Farmacia", "2026-10-12"),
        ],
        receipt={**DOCUMENTS["purchase"], "occurred_on": DAY},
    )
    assert mutations.read_refusal(batch) is None
    read = mutations.project_read(
        mutations.new_candidate(str(uuid4()), draft.created_at), None, uuid4(),
        batch, draft, read_tax_id=lambda: OWN,
    )
    assert (read.facts.occurred_on.state, read.facts.kind.state) == ("unknown", "unknown")


@pytest.mark.parametrize("total", [TOTAL, None])
def test_a_read_never_replaces_the_date_a_person_gave(total: str | None) -> None:
    typed = BusinessFacts(
        occurred_on=Known(value=date.fromisoformat(DAY), origin="member_set", source_ids=(uuid4(),))
    )
    left_blank = BusinessFacts(occurred_on=Unknown(origin="member_set", source_ids=(uuid4(),)))

    for held in (typed, left_blank):
        _, read = _read(DOCUMENTS["purchase"], total, uuid4(), before=held)
        assert read.facts.occurred_on == held.occurred_on

    another_day = typed.occurred_on.model_copy(update={"value": date(2026, 10, 12)})
    with pytest.raises(ActionError, match="receipt_requires_review"):
        _read(
            DOCUMENTS["purchase"], total, uuid4(),
            before=typed.model_copy(update={"occurred_on": another_day}),
        )


@pytest.mark.parametrize("total", [TOTAL, None])
def test_the_qr_date_replaces_the_date_the_reader_read(total: str | None) -> None:
    stated = date(2026, 10, 9)
    qr = parse_dgii_url(URL).model_copy(
        update={"encf": DOCUMENTS["purchase"]["ecf"], "rnc_emisor": SUPPLIER, "fecha_emision": stated}
    )
    _, read = _read(DOCUMENTS["purchase"], total, uuid4(), qr=qr)
    assert (read.facts.occurred_on.value, read.facts.occurred_on.origin) == (stated, "qr_decoded")
