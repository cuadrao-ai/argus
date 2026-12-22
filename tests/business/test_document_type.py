"""The document type a read sets and a person changes: who wins, what the
type means for the kind, the bill mark and the declaration."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from argus.domain.business.actions import mutations, sources
from argus.domain.business.contracts.actions import ExistingDraft
from argus.domain.business.contracts.facts import BusinessFacts, Known
from argus.domain.business.document_type import (
    Party,
    counterparty,
    resolved_document_type,
)
from argus.domain.business.fiscal_identity import NCF_TYPES
from argus.domain.ingestion.documents.dgii_qr import parse_dgii_url
from argus.domain.ingestion.documents.models import ExtractionBatch, ReceiptDetails
from argus.domain.ingestion.reconcile.model import ImportEvent

from tests.business.test_venta import _actor, _draft
from tests.dgii_qr_support import RNC as QR_ISSUER
from tests.dgii_qr_support import URL

OWN = "131000002"
OTHER = "101000007"


@pytest.mark.parametrize(
    "issuer,own,expected",
    [
        (OWN, OWN, "venta"),
        ("1-31-00000-2", OWN, "venta"),
        ("131 00000 2", "1-31-00000-2", "venta"),
        ("001-0000000-1", "00100000001", "venta"),
        (OTHER, OWN, "recibo"),
        (OWN, None, "recibo"),
        (None, OWN, "recibo"),
        (None, None, "recibo"),
        ("RNC 131000002", OWN, "recibo"),
        ("1310000021", "1310000021", "recibo"),
        ("000000000", "000000000", "recibo"),
    ],
)
def test_only_the_business_own_identity_reads_as_a_venta(issuer, own, expected):
    assert resolved_document_type(None, issuer, own, buyer_tax_id=None)[0] == expected


def _batch(rnc: str | None, qr: bool = False) -> ExtractionBatch:
    return ExtractionBatch(
        complete=True,
        readable=True,
        candidates=(),
        receipt=ReceiptDetails(total="118.00", currency="DOP", rnc=rnc),
        dgii_qr=parse_dgii_url(URL) if qr else None,
    )


def _event(business: dict | None = None) -> ImportEvent:
    now = datetime.now(timezone.utc)
    return ImportEvent(
        str(uuid4()),
        str(uuid4()),
        "open",
        "transaction",
        None,
        None,
        None,
        (),
        {} if business is None else {"business": business},
        None,
        None,
        now,
        now,
        2,
    )



@pytest.mark.parametrize(
    "named,printed,qr,previous,expected",
    [
        ("recibo", OWN, False, None, ("recibo", False)),
        ("venta", OTHER, False, None, ("venta", False)),
        (None, OWN, False, None, ("venta", True)),
        (None, OTHER, False, None, ("recibo", True)),
        (None, OTHER, True, None, ("venta", True)),
        (None, QR_ISSUER, True, None, ("venta", True)),
        (None, OWN, False, {"document_type": "recibo"}, ("recibo", False)),
        (
            None,
            OTHER,
            False,
            {"document_type": "venta", "document_type_detected": True},
            ("venta", True),
        ),
    ],
)
def test_the_named_type_wins_then_the_draft_then_the_issuer(
    named, printed, qr, previous, expected
):
    """The QR's issuer is the business here, whatever RNC the read printed."""

    own = QR_ISSUER if qr else OWN
    batch = _batch(printed, qr)
    found = mutations._read_document_type(
        _event(previous),
        _draft(document_type=named),
        batch,
        *mutations._parties(batch), own,
    )
    assert found == expected


def test_the_issuer_from_the_qr_outranks_a_printed_own_rnc():
    batch = _batch(OWN, qr=True)
    found = mutations._read_document_type(
        _event(), _draft(), batch, *mutations._parties(batch), OWN
    )
    assert found == ("recibo", True)


def _known(value: str, source) -> dict:  # noqa: ANN001
    return Known(value=value, origin="extracted", source_ids=(source,)).model_dump(
        mode="json"
    )


SALE = {
    "form": "607",
    "id_type": "1",
    "modified_ncf": None,
    "selective_tax": "0.00",
    "other_taxes": "0.00",
    "legal_tip": "0.00",
    "income_type": "01",
    "withheld_on": None,
    "billed_amount": "100.00",
    "itbis_withheld_by_third_parties": "0.00",
    "itbis_perceived": "0.00",
    "income_withheld_by_third_parties": "0.00",
    "income_perceived": "0.00",
    "cash": "118.00",
    "card": "0.00",
    "bank": "0.00",
    "credit": "0.00",
    "gift": "0.00",
    "barter": "0.00",
    "other_payment": "0.00",
}


def _revised(  # noqa: ANN001
    monkeypatch, previous: dict, document_type: str, printed: str = OTHER
) -> dict:
    source = uuid4()
    facts = BusinessFacts.model_validate(
        {
            "kind": _known(previous["kind"], source),
            "fiscal": {"rnc": _known(printed, source)},
        }
    ).model_dump(mode="json")
    event = _event(
        {
            "schema_version": 1,
            "document_type": previous["document_type"],
            "document_type_detected": True,
            "facts": facts,
            "dgii": previous.get("dgii"),
            "bill_mark": previous.get("bill_mark"),
        }
    )
    actor = _actor().model_copy(update={"actor_kind": "member"})
    tx = SimpleNamespace(
        context=SimpleNamespace(
            owner_id=event.user_id, actor=SimpleNamespace(space_id=uuid4())
        ),
        imports=SimpleNamespace(put_event=Mock()),
        rows=Mock(return_value=[{"business_rnc": OWN}]),
    )
    monkeypatch.setattr(sources, "require_sources", lambda *args: None)
    monkeypatch.setattr(sources, "attach", lambda *args: None)
    monkeypatch.setattr(mutations, "validate_facts", lambda *args: None)
    monkeypatch.setattr(mutations, "_open_for_type", lambda *args: event)
    # No stored read reaches this draft: the type alone gives the facts meaning.
    monkeypatch.setattr(mutations.dossier, "newest_read", lambda *args, **kwargs: None)
    mutations.revise(
        tx,
        ExistingDraft(draft_id=event.id, version=event.version),
        None,
        (uuid4(),),
        actor,
        document_type=document_type,
    )
    return tx.imports.put_event.call_args.args[0].resolution["business"]


def test_a_venta_made_a_receipt_is_a_purchase_without_its_607_declaration(
    monkeypatch,
):
    saved = _revised(
        monkeypatch,
        {"kind": "income", "document_type": "venta", "dgii": SALE},
        "recibo",
    )
    assert (saved["document_type"], saved.get("document_type_detected", False)) == (
        "recibo",
        False,
    )
    assert (saved["facts"]["kind"]["value"], saved["facts"]["kind"]["origin"]) == (
        "expense",
        "member_set",
    )
    assert saved["facts"]["fiscal"]["rnc"]["value"] == OTHER
    assert saved["dgii"] is None


def test_a_receipt_made_a_venta_is_income_and_loses_the_payable_mark(monkeypatch):
    saved = _revised(
        monkeypatch,
        {
            "kind": "expense",
            "document_type": "recibo",
            "bill_mark": mutations.PAYABLE_BILL_MARK,
        },
        "venta",
    )
    assert saved["document_type"] == "venta"
    assert saved["facts"]["kind"]["value"] == "income"
    assert saved["bill_mark"] is None


def test_confirming_the_detected_type_keeps_the_facts_and_the_declaration(
    monkeypatch,
):
    saved = _revised(
        monkeypatch,
        {"kind": "income", "document_type": "venta", "dgii": SALE},
        "venta",
    )
    assert (saved["document_type"], saved.get("document_type_detected", False)) == (
        "venta",
        False,
    )
    assert saved["facts"]["kind"]["origin"] == "extracted"
    assert saved["dgii"]["form"] == "607"


@pytest.mark.parametrize(
    "capabilities,state,expected",
    [
        (("read", "prepare"), "open", True),
        (("read",), "open", False),
        (("read", "prepare"), "accepted", False),
        (("read", "prepare", "approve"), "accepted", True),
    ],
)
def test_a_listed_receipt_type_is_editable_by_preparers_while_open_and_owners_after_acceptance(
    monkeypatch, capabilities, state, expected
):
    from argus.api import business_drafts
    from argus.domain.business.transactions import GrantImportStore

    draft = str(uuid4())
    business = {
        "schema_version": 1,
        "document_type": "venta",
        "document_type_detected": True,
        "facts": BusinessFacts().model_dump(mode="json"),
    }
    row = {
        "id": draft,
        "state": state,
        "version": 2,
        "attention": None,
        "activity_id": None,
        "resolution": {"business": business},
        "marks": {},
    }
    summary = {"id": str(uuid4()), "document_type": "recibo"}
    monkeypatch.setattr(
        "argus.api.business_receipt_activity.project",
        lambda context, views, **_: [business_drafts.draft_overlay(summary, [row])],
    )
    context = SimpleNamespace(
        service=SimpleNamespace(
            imports=SimpleNamespace(store=Mock(spec=GrantImportStore))
        ),
        record_context=SimpleNamespace(capabilities=capabilities),
    )
    [view] = business_drafts.bridged(context, [summary])
    assert (view["document_type"], view["document_type_detected"]) == ("venta", True)
    assert view.get("document_type_editable") is expected


@pytest.mark.parametrize(
    "printed,kept", [(OTHER, True), (OWN, False), ("1-31-00000-2", False)]
)
def test_a_venta_never_names_the_business_as_its_client(monkeypatch, printed, kept):
    """The Business's own number on its invoice is the issuer, not the client."""

    saved = _revised(
        monkeypatch, {"kind": "expense", "document_type": "recibo"}, "venta", printed
    )
    rnc = saved["facts"]["fiscal"]["rnc"]
    assert (rnc["state"], rnc["value"]) == (
        ("known", printed) if kept else ("unknown", None)
    )
    back = _revised(
        monkeypatch, {"kind": "income", "document_type": "venta"}, "recibo", OWN
    )
    assert back["facts"]["fiscal"]["rnc"]["value"] == OWN


@pytest.mark.parametrize("code", ["B11", "B13", "B17", "E41", "E43", "E47"])
@pytest.mark.parametrize("named", [None, "recibo", "venta"])
def test_buyer_issued_numbers_are_purchases_unless_named(code, named):
    number = code + "0" * (7 if code.startswith("B") else 9) + "1"
    assert resolved_document_type(
        named, OWN, OWN, buyer_tax_id=OTHER, number=number
    ) == (named or "recibo", named is None)


@pytest.mark.parametrize(
    "code,issuer,buyer,qr_buyer,expected_side,expected_id",
    [
        ("B11", OWN, OTHER, None, "buyer", OTHER),
        ("B11", OTHER, OWN, None, "issuer", OTHER),
        ("B11", OWN, None, None, "unknown", None),
        ("B11", OWN, OWN, None, "unknown", None),
        ("E41", OWN, OTHER, OTHER, "buyer", OTHER),
        ("E41", OTHER, OWN, OTHER, "issuer", OTHER),
        ("E41", OTHER, OWN, None, "issuer", OTHER),
        ("E41", OWN, OWN, OWN, "unknown", None),
        ("B13", OWN, OTHER, None, "issuer", OWN),
    ],
)
def test_the_buyer_issued_purchase_uses_its_supplier(code, issuer, buyer, qr_buyer, expected_side, expected_id):
    from argus.domain.business.document_type import qr_counterparty_tax_id
    from argus.domain.ingestion.documents.dgii_qr import fill_from_qr
    from argus.domain.ingestion.documents.extractor import fiscal_facts_from_receipt

    number = code + "0" * (7 if code.startswith("B") else 9) + "1"
    qr = parse_dgii_url(URL).model_copy(update={"rnc_emisor": OWN, "rnc_comprador": qr_buyer, "encf": number}) if code.startswith("E") else None
    receipt = ReceiptDetails(merchant="Issuer", buyer_name="Buyer" if buyer else None, rnc=issuer, buyer_rnc=buyer)
    batch = _batch(issuer).model_copy(update={"receipt": receipt.model_copy(update={"total": "118.00", "currency": "DOP"}), "dgii_qr": qr})
    printed = mutations.printed_parties(batch)
    i, b = mutations._parties(batch, printed=printed)
    other = counterparty("recibo", issuer=i, buyer=b, business_tax_id=OWN, number=number, printed=printed, qr=qr)
    assert other.side == expected_side
    source = uuid4()
    facts = BusinessFacts(fiscal=fiscal_facts_from_receipt(mutations._side_read(receipt, other.side), source_id=source)).model_dump(mode="json")
    facts = fill_from_qr(facts, qr, source, fill_amount=False, rnc_side=other.qr_side or other.side)
    assert facts["fiscal"]["rnc"]["value"] == expected_id
    if other.side == "unknown":
        assert other.name is None
        assert qr_counterparty_tax_id(qr, other.qr_side or other.side) is None


def test_the_buyer_issued_types_include_every_own_supplier():
    assert {code for code, kind in NCF_TYPES.items() if kind.buyer_issued} == {"B11", "B13", "B17", "E41", "E43", "E47"}
    assert all(not kind.filer_is_supplier or kind.buyer_issued for kind in NCF_TYPES.values())

@pytest.mark.parametrize("code", (*NCF_TYPES, None, "malformed"))
@pytest.mark.parametrize("issuer,buyer", [(OWN, OTHER), (OTHER, OWN), (OWN, OWN), (OTHER, OTHER)])
@pytest.mark.parametrize("named", [None, "recibo", "venta"])
def test_document_type_and_counterparty_across_all_fiscal_numbers(code, issuer, buyer, named):
    number = code + "0" * (7 if code.startswith("B") else 9) + "1" if code in NCF_TYPES else code
    buyer_issued = code in {"B11", "B13", "B17", "E41", "E43", "E47"}
    kind = named or ("venta" if issuer == OWN and not buyer_issued else "recibo")
    assert resolved_document_type(named, issuer, OWN, buyer_tax_id=buyer, number=number) == (kind, named is None)
    other = counterparty(kind, issuer=Party("Issuer", issuer), buyer=Party("Buyer", buyer), business_tax_id=OWN, number=number)
    if kind == "recibo" and code in {"B11", "E41"} and issuer == OWN:
        assert (other.side, other.name) == (("unknown", None) if buyer == OWN else ("buyer", "Buyer"))
    elif kind == "recibo":
        assert (other.side, other.name) == ("issuer", "Issuer")
    elif buyer != OWN:
        assert (other.side, other.name) == ("buyer", "Buyer")
    else:
        assert (other.side, other.name) == (("buyer", None) if issuer == OWN else ("issuer", "Issuer"))


@pytest.mark.parametrize("code", ["B11", "B13", "E41"])
def test_read_projects_buyer_issued_purchase_to_the_correct_fiscal_party(code):
    qr = code.startswith("E")
    number = code + "0" * (7 if not qr else 9) + "1"
    batch = _batch(OWN, qr=qr)
    receipt = batch.receipt.model_copy(update={
        "rnc": OTHER if qr else OWN,
        "merchant": "Issuer",
        "buyer_name": "Supplier",
        "buyer_rnc": OWN if qr else OTHER,
        "ncf": None if qr else number,
        "ecf": number if qr else None,
    })
    batch = batch.model_copy(update={
        "receipt": receipt,
        "dgii_qr": batch.dgii_qr.model_copy(update={"encf": number, "rnc_emisor": OWN, "rnc_comprador": OTHER}) if qr else None,
    })
    projected = mutations.project_read(_event(), None, uuid4(), batch, _draft(), read_tax_id=lambda: OWN)
    assert (projected.document_type, projected.detected) == ("recibo", True)
    assert projected.facts.fiscal.rnc.value == (OWN if code == "B13" else OTHER)
