from datetime import datetime, timedelta, timezone
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from argus.domain.business.actions import BusinessActions
from argus.domain.business.authority import ActionError
from argus.domain.business.contracts.actions import AttachmentPreparationBinding
from argus.domain.business.contracts.authority import ActorProvenance
from argus.domain.ingestion.documents.models import DocumentDraft


@pytest.fixture
def checked(monkeypatch):
    now = datetime.now(timezone.utc)
    data = b"synthetic receipt"
    digest = sha256(data).hexdigest()
    actor = ActorProvenance(
        actor_id=uuid4(),
        actor_kind="extractor",
        display_name="Test",
        grant_id=uuid4(),
        issuer_id=uuid4(),
        issuer_display_name="Test owner",
    )
    binding = AttachmentPreparationBinding(
        binding_id=uuid4(),
        space_id=uuid4(),
        owner_id=uuid4(),
        connection_id=uuid4(),
        source_sha256=digest,
        actor=actor,
        target=None,
        consent=True,
        captured_at=now,
    )
    draft = DocumentDraft(
        connection_id=str(binding.connection_id),
        filename="receipt.txt",
        media_type="text/plain",
        sha256=digest,
        size_bytes=len(data),
        consent=True,
        created_at=now,
        updated_at=now,
    )
    row = dict(
        draft=draft.model_dump(mode="json"),
        preparation_binding=binding.model_dump(mode="json"),
        source_path=None,
        inline_sha256=digest,
        source_sha256=None,
        lease_holder="holder",
        lease_until=now + timedelta(minutes=1),
        checked_at=now,
        preparation_job=None,
    )
    service = object.__new__(BusinessActions)
    service._attachment_row = Mock(return_value=row)
    tx = SimpleNamespace(
        authorization=SimpleNamespace(provenance=actor),
        connection=object(),
        read_only=False,
        context=SimpleNamespace(actor=SimpleNamespace(space_id=binding.space_id)),
        # The read asks the Business for its RNC; this Business has none.
        rows=Mock(return_value=[{"business_rnc": None}]),
    )
    monkeypatch.setattr(
        "argus.domain.business.actions.service.email_connection_standing",
        Mock(return_value=None),
    )
    return service, tx, binding, row


def test_original_bytes_authority_and_lease_pass(checked):
    service, tx, binding, row = checked
    actual, _ = service._checked_attachment(tx, binding, "holder", None)
    assert actual is row


@pytest.mark.parametrize("changed", ["actor_id", "grant_id", "issuer_id", "actor_kind"])
def test_changed_authority_refused(checked, changed):
    service, tx, binding, _ = checked
    tx.authorization.provenance = binding.actor.model_copy(
        update={changed: "member" if changed == "actor_kind" else uuid4()}
    )
    with pytest.raises(ActionError, match="business_preparation_authority_changed"):
        service._checked_attachment(tx, binding, "holder", None)


@pytest.mark.parametrize(
    "changed",
    ["bytes", "missing", "digest", "consent", "available", "lease", "holder", "attempt"],
)
def test_changed_evidence_or_attempt_refused(checked, changed):
    service, tx, binding, row = checked
    if changed == "bytes":
        row["inline_sha256"] = sha256(b"other receipt").hexdigest()
    elif changed == "missing":
        row["inline_sha256"] = None
    elif changed == "digest":
        row["source_sha256"] = "f" * 64
    elif changed == "consent":
        row["draft"]["consent"] = False
    elif changed == "available":
        row["draft"]["source_available"] = False
    elif changed == "lease":
        row["lease_until"] = row["checked_at"]
    elif changed == "holder":
        row["lease_holder"] = "other"
    else:
        row["preparation_job"] = {"attempt_id": "other"}
    with pytest.raises(ActionError):
        service._checked_attachment(tx, binding, "holder", None)


def test_receipt_projection_keeps_unknown_fiscal_and_verified_values(
    checked, monkeypatch
):
    from argus.domain.business.actions import mutations, sources
    from argus.domain.business.contracts.actions import ExistingDraft
    from argus.domain.business.contracts.facts import BusinessFacts
    from argus.domain.ingestion.contract import ImportCandidate, SourceRef
    from argus.domain.ingestion.documents.models import ExtractionBatch, ReceiptDetails

    _, tx, binding, row = checked
    source_id = uuid4()
    draft = DocumentDraft.model_validate(row["draft"])
    candidate = ImportCandidate(
        source=SourceRef(
            source="statement",
            connection_id=draft.connection_id,
            external_id=draft.sha256,
            observed_at=draft.created_at,
        ),
        evidence="transaction",
        direction="outflow",
        amount="250.50",
        currency="DOP",
        kind_hint="expense",
        merchant="Owner named shop",
    )
    batch = ExtractionBatch(
        complete=True,
        readable=True,
        candidates=(candidate,),
        receipt=ReceiptDetails(total="250.50", currency="DOP"),
    )
    event = mutations.new_candidate(str(binding.owner_id), draft.created_at)
    prior = BusinessFacts.model_validate(
        {
            "counterparty": {
                "state": "known",
                "value": "Owner named shop",
                "origin": "owner_stated",
                "source_ids": [str(uuid4())],
            }
        }
    )
    monkeypatch.setattr(sources, "record_source", lambda *args: source_id)
    monkeypatch.setattr(mutations, "event_at", lambda *args: event)
    monkeypatch.setattr(mutations, "facts_of", lambda *args: prior)
    save = Mock(return_value="saved")
    monkeypatch.setattr(mutations, "save_revision", save)
    assert (
        mutations.prepare_attachment(
            tx, ExistingDraft(draft_id=event.id, version=1), batch, draft, binding.actor
        )
        == "saved"
    )
    after = save.call_args.args[3]
    assert after.counterparty == prior.counterparty
    assert after.amount.verified is False
    assert after.amount.source_ids == (source_id,)
    assert after.fiscal.rnc.state == "unknown"
    assert after.fiscal.itbis.state == "unknown"


@pytest.mark.parametrize("field", ["amount", "fiscal"])
@pytest.mark.parametrize("origin", ["extracted", "matched", "owner_stated", "member_set"])
@pytest.mark.parametrize("incoming", ["absent", "equal", "conflict"])
def test_existing_receipt_facts_are_never_silently_replaced(
    checked, monkeypatch, field, origin, incoming
):
    from argus.domain.business.actions import mutations, sources
    from argus.domain.business.contracts.actions import ExistingDraft
    from argus.domain.business.contracts.facts import BusinessFacts
    from argus.domain.ingestion.contract import ImportCandidate, SourceRef
    from argus.domain.ingestion.documents.models import ExtractionBatch, ReceiptDetails

    _, tx, binding, row = checked
    draft = DocumentDraft.model_validate(row["draft"])
    prior_fact = {
        "state": "known",
        "value": "250.5",
        "origin": origin,
        "verified": False,
        "source_ids": [str(uuid4())],
    }
    prior = BusinessFacts.model_validate(
        {"amount": prior_fact} if field == "amount" else {"fiscal": {"itbis": prior_fact}}
    )
    value = None if incoming == "absent" else "250.50" if incoming == "equal" else "300"
    candidate = ImportCandidate(
        source=SourceRef(
            source="statement",
            connection_id=draft.connection_id,
            external_id=draft.sha256,
            observed_at=draft.created_at,
        ),
        evidence="transaction",
        direction="outflow",
        amount=value if field == "amount" else "1000",
        currency="DOP",
    )
    batch = ExtractionBatch(
        complete=True,
        readable=True,
        candidates=(candidate,),
        receipt=ReceiptDetails(itbis=value if field == "fiscal" else None),
    )
    event = mutations.new_candidate(str(binding.owner_id), draft.created_at)
    monkeypatch.setattr(sources, "record_source", lambda *args: uuid4())
    monkeypatch.setattr(mutations, "event_at", lambda *args: event)
    monkeypatch.setattr(mutations, "facts_of", lambda *args: prior)
    save = Mock()
    monkeypatch.setattr(mutations, "save_revision", save)
    target = ExistingDraft(draft_id=event.id, version=1)
    if incoming == "conflict":
        with pytest.raises(ActionError, match="receipt_requires_review"):
            mutations.prepare_attachment(tx, target, batch, draft, binding.actor)
        save.assert_not_called()
    else:
        mutations.prepare_attachment(tx, target, batch, draft, binding.actor)
        after = save.call_args.args[3]
        assert (after.amount if field == "amount" else after.fiscal.itbis) == (
            prior.amount if field == "amount" else prior.fiscal.itbis
        )


def test_a_second_read_of_the_lines_keeps_the_first_and_asks_no_review():
    from argus.domain.business.actions.mutations import _retain_or_fill

    def lines(amount: str) -> dict:
        return {
            "state": "known",
            "value": [{"kind": "service", "amount": amount, "itbis_rate": None}],
            "origin": "extracted",
            "source_ids": [str(uuid4())],
            "verified": False,
        }

    first, second = lines("300"), lines("310")
    assert _retain_or_fill(first, second, first_kept=True) == first
    with pytest.raises(ActionError, match="receipt_requires_review"):
        _retain_or_fill(first, second)


@pytest.mark.parametrize("origin", ["owner_stated", "member_set", "matched"])
def test_explicit_uncertainty_survives_a_known_extraction(origin):
    from argus.domain.business.actions.mutations import _retain_or_fill

    prior = {
        "state": "unknown",
        "value": None,
        "origin": origin,
        "source_ids": [str(uuid4())],
        "verified": False,
    }
    incoming = {
        "state": "known",
        "value": "250.5",
        "origin": "extracted",
        "source_ids": [str(uuid4())],
        "verified": False,
    }
    assert _retain_or_fill(prior, incoming) == prior


@pytest.mark.parametrize("origin", [None, "extracted"])
def test_extraction_fills_unassigned_or_extracted_unknown(origin):
    from argus.domain.business.actions.mutations import _retain_or_fill

    prior = {
        "state": "unknown",
        "value": None,
        "origin": origin,
        "source_ids": [],
        "verified": False,
    }
    incoming = {
        "state": "known",
        "value": "250.5",
        "origin": "extracted",
        "source_ids": [str(uuid4())],
        "verified": False,
    }
    assert _retain_or_fill(prior, incoming) == incoming


@pytest.mark.parametrize("currency", ["DOP", "USD"])
def test_extracted_currency_replaces_unsourced_dop_default(currency):
    from argus.domain.business.actions.mutations import _retain_or_fill

    prior = {
        "state": "known",
        "value": "DOP",
        "origin": "default",
        "source_ids": [],
        "verified": False,
    }
    incoming = {
        "state": "known",
        "value": currency,
        "origin": "extracted",
        "source_ids": [str(uuid4())],
        "verified": False,
    }
    assert _retain_or_fill(prior, incoming, currency=True) == incoming
    if currency != "DOP":
        with pytest.raises(ActionError, match="receipt_requires_review"):
            _retain_or_fill(prior, incoming)


@pytest.mark.parametrize(
    ("currency", "fiscal", "expected_currency", "fires", "uncertain"),
    [
        (None, {"ncf": " b0100000001 "}, "DOP", True, ()),
        (None, {"ecf": "E310000000001"}, "DOP", True, ()),
        (None, {}, None, False, ()),
        (None, {"ncf": "B01000001"}, None, False, ()),
        ("USD", {"ncf": "B0100000001"}, "USD", False, ()),
        ("DOP", {"ncf": "B0100000001"}, "DOP", False, ()),
        ("USD", {"ncf": "B0100000001"}, None, False, ("currency",)),
        (None, {"ncf": "B0100000001"}, "DOP", True, ("currency",)),
    ],
    ids=["unknown-ncf", "unknown-ecf", "no-ncf", "malformed-ncf", "usd", "dop", "uncertain-usd", "absent-marked-uncertain"],
)
def test_fiscal_receipt_defaults_only_unknown_currency_before_save(
    checked, monkeypatch, currency, fiscal, expected_currency, fires, uncertain
):
    from argus.domain.business.actions import mutations, sources
    from argus.domain.ingestion.contract import ImportCandidate, SourceRef
    from argus.domain.ingestion.documents.models import ExtractionBatch, ReceiptDetails
    from loguru import logger

    _, tx, binding, row = checked
    draft = DocumentDraft.model_validate(row["draft"])
    tx.context.owner_id = str(binding.owner_id)
    candidate = ImportCandidate(
        source=SourceRef(
            source="statement",
            connection_id=draft.connection_id,
            external_id=draft.sha256,
            observed_at=draft.created_at,
        ),
        evidence="transaction",
        direction="outflow",
        amount="1180",
        currency=currency,
        kind_hint="expense",
        merchant="Synthetic shop",
        uncertain=uncertain,
    )
    batch = ExtractionBatch(
        complete=True,
        readable=True,
        candidates=(candidate,),
        receipt=ReceiptDetails(total="1180", currency=currency, **fiscal),
    )
    event = mutations.new_candidate(str(binding.owner_id), draft.created_at)
    source_id = uuid4()
    monkeypatch.setattr(mutations, "new_candidate", lambda *args: event)
    monkeypatch.setattr(sources, "record_source", lambda *args: source_id)
    save = Mock()
    monkeypatch.setattr(mutations, "save_revision", save)
    records = []
    sink = logger.add(lambda message: records.append(message.record), level="INFO")
    try:
        mutations.prepare_attachment(tx, None, batch, draft, binding.actor)
    finally:
        logger.remove(sink)

    fact = save.call_args.args[3].currency
    assert fact.value == expected_currency
    assert fact.state == ("known" if expected_currency else "unknown")
    assert fact.origin == ("default" if fires else "extracted")
    assert fact.verified is False
    assert fact.source_ids == (() if fires else (source_id,))
    rule_logs = [
        record
        for record in records
        if "fiscal_receipt_currency_default" in record["message"]
    ]
    assert len(rule_logs) == int(fires)
    if fires:
        assert rule_logs[0]["level"].name == "INFO"
        assert rule_logs[0]["message"] == (
            f"business_post_read_rule draft_id={event.id} "
            "rule=fiscal_receipt_currency_default"
        )


@pytest.mark.parametrize(
    ("state", "origin"),
    [
        ("known", "owner_stated"),
        ("known", "member_set"),
        ("known", "extracted"),
        ("owner_does_not_know", "owner_stated"),
        ("owner_does_not_know", "member_set"),
        ("unknown", "owner_stated"),
        ("unknown", "member_set"),
        ("unknown", "matched"),
        ("unknown", None),
        ("unknown", "extracted"),
    ],
)
@pytest.mark.parametrize("read_currency", [None, "DOP"])
def test_existing_currency_takes_precedence_over_fiscal_receipt_default(
    checked, monkeypatch, state, origin, read_currency
):
    from argus.domain.business.actions import mutations, sources
    from argus.domain.business.contracts.actions import ExistingDraft
    from argus.domain.business.contracts.facts import BusinessFacts
    from argus.domain.ingestion.contract import ImportCandidate, SourceRef
    from argus.domain.ingestion.documents.models import ExtractionBatch, ReceiptDetails

    _, tx, binding, row = checked
    draft = DocumentDraft.model_validate(row["draft"])
    prior = BusinessFacts.model_validate(
        {
            "currency": {
                "state": state,
                "value": "USD" if state == "known" else None,
                "origin": origin,
                "verified": False,
                "source_ids": [str(uuid4())] if origin is not None else [],
            }
        }
    )
    candidate = ImportCandidate(
        source=SourceRef(
            source="statement",
            connection_id=draft.connection_id,
            external_id=draft.sha256,
            observed_at=draft.created_at,
        ),
        evidence="transaction",
        direction="outflow",
        amount="1180",
        currency=read_currency,
    )
    batch = ExtractionBatch(
        complete=True,
        readable=True,
        candidates=(candidate,),
        receipt=ReceiptDetails(total="1180", currency=read_currency, ncf="B0100000001"),
    )
    event = mutations.new_candidate(str(binding.owner_id), draft.created_at)
    monkeypatch.setattr(sources, "record_source", lambda *args: uuid4())
    monkeypatch.setattr(mutations, "event_at", lambda *args: event)
    monkeypatch.setattr(mutations, "facts_of", lambda *args: prior)
    save = Mock()
    monkeypatch.setattr(mutations, "save_revision", save)
    target = ExistingDraft(draft_id=event.id, version=1)
    if read_currency is not None and state in {"known", "owner_does_not_know"}:
        with pytest.raises(ActionError, match="receipt_requires_review"):
            mutations.prepare_attachment(tx, target, batch, draft, binding.actor)
        save.assert_not_called()
        return

    mutations.prepare_attachment(tx, target, batch, draft, binding.actor)
    after = save.call_args.args[3].currency
    if state == "unknown" and origin in {None, "extracted"}:
        assert after.state == "known"
        assert after.value == "DOP"
        assert after.origin == ("default" if read_currency is None else "extracted")
        assert after.verified is False
        if read_currency is None:
            assert after.source_ids == ()
    else:
        assert after == prior.currency


@pytest.mark.parametrize("rows", ["no-rows", "transaction-row", "unclassified-row"])
@pytest.mark.parametrize(
    ("fiscal", "currency", "origin"),
    [
        (
            {"ecf": "E310000000001", "rnc": "199990021", "itbis": "538.50"},
            "DOP",
            "default",
        ),
        ({}, None, "extracted"),
    ],
    ids=["fiscal", "not-fiscal"],
)
def test_a_receipt_total_that_names_no_currency_becomes_a_draft(
    checked, monkeypatch, faker, rows, fiscal, currency, origin
):
    """An incomplete read with a positive total and no currency anywhere is a
    draft, not a refusal: DOP by default when it carries an NCF or e-CF,
    currency unknown for a person to choose when it does not."""

    from decimal import Decimal

    from argus.domain.business.actions import mutations, sources
    from argus.domain.ingestion.documents.extractor import (
        batch_from_result,
        named_currencies,
    )
    from argus.domain.ingestion.documents.models import ExtractionResult
    from loguru import logger

    _, tx, binding, row = checked
    draft = DocumentDraft.model_validate(row["draft"])
    tx.context.owner_id = str(binding.owner_id)
    merchant = faker.company()
    observed = {
        "no-rows": [],
        "transaction-row": [
            dict(
                page=1,
                row=1,
                evidence="transaction",
                amount="10189.45",
                merchant=merchant,
            )
        ],
        "unclassified-row": [dict(page=1, row=1, evidence="unclassified")],
    }[rows]
    result = ExtractionResult.model_validate(
        dict(
            complete=False,
            readable=True,
            pages_read=[1],
            observations=observed,
            receipt=dict(merchant=merchant, total="10189.45", **fiscal),
        )
    )
    batch = batch_from_result(
        result, draft.sha256, draft.connection_id, draft.created_at, 1
    )
    assert named_currencies(batch) == set()
    event = mutations.new_candidate(str(binding.owner_id), draft.created_at)
    monkeypatch.setattr(mutations, "new_candidate", lambda *args: event)
    monkeypatch.setattr(sources, "record_source", lambda *args: uuid4())
    save = Mock()
    monkeypatch.setattr(mutations, "save_revision", save)
    records = []
    sink = logger.add(lambda message: records.append(message.record), level="INFO")
    try:
        mutations.prepare_attachment(tx, None, batch, draft, binding.actor)
    finally:
        logger.remove(sink)

    after = save.call_args.args[3]
    assert (after.amount.state, Decimal(str(after.amount.value))) == (
        "known",
        Decimal("10189.45"),
    )
    assert after.amount.verified is False
    assert (after.currency.value, after.currency.origin) == (currency, origin)
    assert after.currency.state == ("known" if currency else "unknown")
    assert after.currency.verified is False
    fired = [r for r in records if "fiscal_receipt_currency_default" in r["message"]]
    assert len(fired) == int(bool(fiscal))


@pytest.mark.parametrize(
    ("named", "currency"),
    [
        ({"rnc": "199990021"}, None),
        ({"ncf": "B0100000001"}, "DOP"),
        ({"ecf": "E310000000001"}, "DOP"),
        ({"rnc": "199990021", "ncf": "B0100000001"}, "DOP"),
        ({}, "refused"),
        ({"rnc": "  ", "ncf": "", "ecf": None}, "refused"),
    ],
    ids=["rnc", "ncf", "e-ncf", "rnc-and-ncf", "merchant-only", "blank-numbers"],
)
def test_an_incomplete_receipt_with_no_total_is_a_draft_when_it_names_its_supplier(
    checked, monkeypatch, faker, named, currency
):
    """The top half of a long receipt, cut off before its total, becomes a
    draft with the amount left for a person when the read names the supplier
    RNC, the NCF or the e-NCF. A read that names only a merchant is refused."""

    from argus.domain.business.actions import mutations, sources
    from argus.domain.ingestion.documents.extractor import batch_from_result
    from argus.domain.ingestion.documents.models import ExtractionResult

    _, tx, binding, row = checked
    draft = DocumentDraft.model_validate(row["draft"])
    tx.context.owner_id = str(binding.owner_id)
    merchant = faker.company()
    result = ExtractionResult.model_validate(
        dict(
            complete=False,
            readable=True,
            pages_read=[1],
            observations=[],
            receipt=dict(merchant=merchant, **named),
        )
    )
    batch = batch_from_result(
        result, draft.sha256, draft.connection_id, draft.created_at, 1
    )
    monkeypatch.setattr(sources, "record_source", lambda *args: uuid4())
    save = Mock()
    monkeypatch.setattr(mutations, "save_revision", save)

    if currency == "refused":
        with pytest.raises(ActionError, match="receipt_requires_review"):
            mutations.prepare_attachment(tx, None, batch, draft, binding.actor)
        save.assert_not_called()
        return
    mutations.prepare_attachment(tx, None, batch, draft, binding.actor)

    after = save.call_args.args[3]
    assert (after.amount.state, after.amount.value) == ("unknown", None)
    assert (after.counterparty.state, after.counterparty.value) == ("known", merchant)
    for field in ("rnc", "ncf", "ecf"):
        fact = getattr(after.fiscal, field)
        read = named.get(field)
        assert (fact.state, fact.value) == (
            ("known", read) if read else ("unknown", None)
        ), field
    assert after.currency.value == currency


@pytest.mark.parametrize(
    ("path", "total", "amount"),
    [
        ("purchase-row", "0.00", None),
        ("fiscal-bill", "0.00", None),
        ("fiscal-bill", "01180.00", "1180"),
        ("priced-total", "01180.00", "1180"),
        ("total-with-no-currency", "01180.00", "1180"),
    ],
)
def test_a_read_amount_the_facts_cannot_hold_leaves_a_review_draft(
    checked, monkeypatch, faker, path, total, amount
):
    """The model's amount is external data. A leading zero is dropped, and an
    amount of zero is unknown, so the read is a review draft a person can
    finish, never a hand-off that fails on every retry."""

    from decimal import Decimal

    from argus.domain.business.actions import mutations, sources
    from argus.domain.business.actions.facts import validate_facts
    from argus.domain.ingestion.documents.extractor import batch_from_result
    from argus.domain.ingestion.documents.models import ExtractionResult
    from loguru import logger

    _, tx, binding, row = checked
    draft = DocumentDraft.model_validate(row["draft"])
    tx.context.owner_id = str(binding.owner_id)
    merchant = faker.company()
    receipt = dict(merchant=merchant, total=total, currency="DOP")
    observed = []
    if path == "purchase-row":
        observed = [
            dict(
                page=1,
                row=1,
                evidence="transaction",
                amount=total,
                currency="DOP",
                direction="outflow",
                kind_hint="expense",
                merchant=merchant,
            )
        ]
    elif path == "fiscal-bill":
        receipt["ncf"] = "B0100000001"
    elif path == "total-with-no-currency":
        receipt["currency"] = None
    result = ExtractionResult.model_validate(
        dict(
            complete=path == "purchase-row",
            readable=True,
            pages_read=[1],
            observations=observed,
            receipt=receipt,
        )
    )
    batch = batch_from_result(
        result, draft.sha256, draft.connection_id, draft.created_at, 1
    )
    event = mutations.new_candidate(str(binding.owner_id), draft.created_at)
    monkeypatch.setattr(mutations, "new_candidate", lambda *args: event)
    monkeypatch.setattr(sources, "record_source", lambda *args: uuid4())
    saved = []

    def save(tx, event, before, after, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003
        validate_facts(tx, after)
        saved.append(after)

    monkeypatch.setattr(mutations, "save_revision", save)
    records = []
    sink = logger.add(lambda message: records.append(message.record), level="INFO")
    try:
        mutations.prepare_attachment(tx, None, batch, draft, binding.actor)
    finally:
        logger.remove(sink)

    [after] = saved
    if amount is None:
        assert (after.amount.state, after.amount.value) == ("unknown", None)
    else:
        assert after.amount.state == "known"
        assert Decimal(after.amount.value) == Decimal(amount)
        assert after.amount.verified is False
    fired = [r for r in records if "rule=read_amount_unknown" in r["message"]]
    assert [r["message"] for r in fired] == (
        [f"business_post_read_rule draft_id={event.id} rule=read_amount_unknown"]
        if amount is None
        else []
    )


@pytest.mark.parametrize(
    ("total", "subtotal", "itbis", "expected"),
    [
        ("11,800.00", "10,000.00", "1,800.00", (None, None, None)),
        ("11800.00", "10,000.00", "1,800.00", ("11800", None, None)),
        ("1000.00", "1000.00", "0.00", ("1000", "1000", "0")),
    ],
)
def test_one_parse_reads_every_receipt_amount_and_only_a_total_must_be_positive(
    checked, monkeypatch, faker, total, subtotal, itbis, expected
):
    """Total, Monto sin ITBIS and ITBIS follow one rule: text with a thousands
    separator is unknown wherever it is read. Zero is a component amount; only
    the purchase total must be positive."""

    from argus.domain.business.actions import mutations, sources
    from argus.domain.business.actions.facts import validate_facts
    from argus.domain.ingestion.documents.extractor import batch_from_result
    from argus.domain.ingestion.documents.models import ExtractionResult

    _, tx, binding, row = checked
    draft = DocumentDraft.model_validate(row["draft"])
    tx.context.owner_id = str(binding.owner_id)
    merchant = faker.company()
    result = ExtractionResult.model_validate(
        dict(
            complete=True,
            readable=True,
            pages_read=[1],
            observations=[
                dict(
                    page=1,
                    row=1,
                    evidence="transaction",
                    amount=total,
                    currency="DOP",
                    direction="outflow",
                    kind_hint="expense",
                    merchant=merchant,
                )
            ],
            receipt=dict(
                merchant=merchant, total=total, subtotal=subtotal, itbis=itbis, currency="DOP"
            ),
        )
    )
    batch = batch_from_result(result, draft.sha256, draft.connection_id, draft.created_at, 1)
    event = mutations.new_candidate(str(binding.owner_id), draft.created_at)
    monkeypatch.setattr(mutations, "new_candidate", lambda *args: event)
    monkeypatch.setattr(sources, "record_source", lambda *args: uuid4())
    saved = []

    def save(tx, event, before, after, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003
        validate_facts(tx, after)
        saved.append(after)

    monkeypatch.setattr(mutations, "save_revision", save)
    mutations.prepare_attachment(tx, None, batch, draft, binding.actor)

    [after] = saved
    assert (after.amount.value, after.net_amount.value, after.fiscal.itbis.value) == expected


def test_bad_read_date_reaches_a_draft_with_a_correction_reason(
    checked, monkeypatch, faker, freeze_new_york_clock
):
    from argus.domain.business.fact_blockers import blockers
    from argus.domain.ingestion.documents.extractor import batch_from_result
    from argus.domain.ingestion.documents.models import ExtractionResult

    freeze_new_york_clock(datetime(2026, 11, 16, 2, tzinfo=timezone.utc))
    from tests.test_business_multi_purchase import _prepared

    _, tx, _, row = checked
    draft = DocumentDraft.model_validate(row["draft"])
    result = ExtractionResult.model_validate({
        "complete": True, "readable": True, "pages_read": [1],
        "observations": [{"page": 1, "row": 1, "evidence": "transaction", "amount": "100", "currency": "DOP", "direction": "outflow", "kind_hint": "expense", "merchant": faker.company(), "occurred_on": "0026-10-05"}],
    })
    batch = batch_from_result(result, draft.sha256, draft.connection_id, draft.created_at, 1)
    outcome, resolution, _ = _prepared(checked, monkeypatch, batch)
    assert outcome.outcome == "applied"
    assert tx.imports.put_event.call_args.args[0].anchor_on is None
    facts = resolution.facts
    assert facts.occurred_on.value.isoformat() == "0026-10-05"
    [reason] = [item for item in blockers(facts, ()) if item.field == "occurred_on"]
    assert reason.code == "business_date_before_minimum"
    assert reason.min_date == "2016-11-15"
