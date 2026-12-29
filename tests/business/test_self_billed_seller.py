"""The seller on a B11 or an E41, the comprobantes a Business issues for what
someone else sold it: read, read again when the Business gets its number, and
read as one of two joined files."""

from __future__ import annotations

from contextlib import nullcontext
from itertools import product
from types import SimpleNamespace
from uuid import uuid4

import pytest
from argus.domain.business.actions import mutations, part_upload, sources
from argus.domain.business.actions.type_recheck import recheck_open_drafts
from argus.domain.business.contracts.actions import ExistingDraft
from argus.domain.business.contracts.facts import BusinessFacts, Known, Unknown
from argus.domain.ingestion.documents.dgii_qr import parse_dgii_url
from argus.domain.ingestion.documents.models import ExtractionBatch, ReceiptDetails

from tests.business import open_drafts
from tests.business.test_document_type import _event
from tests.business.test_venta import _actor, _draft
from tests.dgii_qr_support import URL
from tests.tax_id_support import business_cedula, business_rnc

OWN, OWN_CEDULA = business_rnc(), business_cedula()
RNC_SELLER, CEDULA_SELLER = business_rnc(), business_cedula()
WE, THEY = "El Negocio", "La Vendedora"
#: How a read gives a number: whole, cut short, one digit wrong, run on into a
#: phone, or not at all.
READS = {
    "whole": lambda number: number,
    "dashed": lambda number: f"{number[:3]}-{number[3:8]}-{number[8:]}",
    "cut": lambda number: number[:-1],
    "cut at the start": lambda number: number[2:],
    "first digit wrong": lambda number: f"{(int(number[0]) + 3) % 10}{number[1:]}",
    "last digit wrong": lambda number: f"{number[:-1]}{(int(number[-1]) + 1) % 10}",
    "with a phone": lambda number: f"{number} 809-555-0100",
    "no number": lambda number: None,
}
READ_WHOLE = ("whole", "dashed")
EVERY_READING = tuple(product(READS, READS))


def _number(code: str) -> str:
    return code + "1".zfill(8 if code[0] == "B" else 10)


def _batch(code: str, issuer=(None, None), buyer=(None, None), qr=None) -> ExtractionBatch:
    """One read: the two printed sides as (name, number), and the QR's two."""

    number = _number(code)
    return ExtractionBatch(
        complete=True,
        readable=True,
        candidates=(),
        receipt=ReceiptDetails(
            total="118.00",
            currency="DOP",
            merchant=issuer[0],
            rnc=issuer[1],
            buyer_name=buyer[0],
            buyer_rnc=buyer[1],
            ncf=number if code[0] == "B" else None,
            ecf=number if code[0] == "E" else None,
        ),
        dgii_qr=qr
        and parse_dgii_url(URL).model_copy(
            update={"encf": number, "rnc_emisor": qr[0], "rnc_comprador": qr[1]}
        ),
    )


def _read(batch: ExtractionBatch, own: str | None = OWN) -> BusinessFacts:
    read = mutations.project_read(
        _event(), None, uuid4(), batch, _draft(), read_tax_id=lambda: own
    )
    assert (read.document_type, read.detected) == ("recibo", True)
    return read.facts


def _party(facts: BusinessFacts) -> tuple[str | None, str | None]:
    return facts.counterparty.value, facts.fiscal.rnc.value


@pytest.mark.parametrize("own", [OWN, OWN_CEDULA], ids=["RNC", "cédula"])
@pytest.mark.parametrize("seller", [RNC_SELLER, CEDULA_SELLER], ids=["RNC", "cédula"])
@pytest.mark.parametrize("sold_by", ["issuer", "buyer"])
@pytest.mark.parametrize("qr", ["none", "both sides", "no buyer"])
def test_the_name_and_the_number_are_the_sellers(own, seller, sold_by, qr):
    """Whatever slot the seller is read in and however each number is read, the
    record names the seller or leaves it unknown. It never names the Business,
    nor puts one party's name beside the other's number."""

    stated = {"none": None, "both sides": (own, seller), "no buyer": (own, None)}[qr]
    for ours, theirs in EVERY_READING:
        we, they = (WE, READS[ours](own)), (THEY, READS[theirs](seller))
        issuer, buyer = (they, we) if sold_by == "issuer" else (we, they)
        if qr == "none" and issuer == (WE, None):
            continue  # Nothing in the print says that the issuer is the Business.
        batch = _batch("B11" if qr == "none" else "E41", issuer, buyer, stated)

        name, number = _party(_read(batch, own))

        assert name in (None, THEY), (ours, theirs)
        assert number in {they[1], stated and stated[1]}, (ours, theirs)
        assert number is not None or qr != "both sides", (ours, theirs)
        if ours in READ_WHOLE or (qr == "both sides" and theirs in READ_WHOLE):
            assert name == THEY, (ours, theirs)
            assert number is not None or they[1] is None, (ours, theirs)


@pytest.mark.parametrize("sold_by", ["issuer", "buyer"])
@pytest.mark.parametrize("qr", [None, (OWN, RNC_SELLER)], ids=["print", "QR"])
def test_with_no_business_number_the_pair_is_still_one_partys(sold_by, qr):
    for ours, theirs in EVERY_READING:
        we, they = (WE, READS[ours](OWN)), (THEY, READS[theirs](RNC_SELLER))
        batch = _batch("E41", *((they, we) if sold_by == "issuer" else (we, they)), qr)

        name, number = _party(_read(batch, own=None))

        one_partys = {None: {number}, WE: {OWN, we[1]}, THEY: {they[1]}}
        assert number in one_partys[name], (ours, theirs)


@pytest.mark.parametrize(
    "issuer,buyer,qr,expected",
    [
        ((WE, OWN), (WE, OWN), (OWN, RNC_SELLER), (None, RNC_SELLER)),
        ((THEY, RNC_SELLER), (WE, RNC_SELLER), (OWN, RNC_SELLER), (None, RNC_SELLER)),
        ((WE, READS["cut"](OWN)), (None, None), (OWN, RNC_SELLER), (None, RNC_SELLER)),
        ((None, None), (None, None), (OWN, RNC_SELLER), (None, RNC_SELLER)),
        ((THEY, RNC_SELLER), (None, None), (OWN, None), (THEY, RNC_SELLER)),
        ((WE, None), (THEY, RNC_SELLER), (OWN, None), (THEY, RNC_SELLER)),
        ((WE, OWN), (THEY, RNC_SELLER), (OWN, OWN), (None, None)),
        ((WE, OWN), (WE, OWN), None, (None, None)),
        ((WE, OWN), (None, None), None, (None, None)),
        ((WE, OWN), (WE.upper(), None), (OWN, RNC_SELLER), (None, RNC_SELLER)),
        ((WE, None), (WE, OWN), None, (None, None)),
        ((THEY, RNC_SELLER), (None, None), None, (THEY, RNC_SELLER)),
    ],
    ids=[
        "the print puts the Business on both sides",
        "the print puts the seller's number on both sides",
        "only the Business is printed, misread",
        "nothing is printed",
        "the QR names no buyer and the print only the seller",
        "the QR names no buyer and the issuer prints no number",
        "the QR puts the Business on both sides",
        "no QR and the Business on both sides",
        "no QR and only the Business is printed",
        "the print repeats the Business's name with no number",
        "no QR and the print repeats the Business's name with no number",
        "no QR and only the seller is printed",
    ],
)
def test_the_seller_is_what_the_document_settles(issuer, buyer, qr, expected):
    assert _party(_read(_batch("E41", issuer, buyer, qr))) == expected


def test_a_self_billed_document_of_someone_else_names_its_issuer():
    """The Business is the seller, or no party at all."""

    third = business_rnc()
    batch = _batch("E41", (WE, OWN), (THEY, RNC_SELLER), (RNC_SELLER, OWN))
    assert _party(_read(batch)) == (THEY, RNC_SELLER)
    batch = _batch("E41", (THEY, RNC_SELLER), ("Otra", third), (third, RNC_SELLER))
    assert _party(_read(batch)) == ("Otra", third)
    batch = _batch("B11", (THEY, RNC_SELLER), ("Otra", third))
    assert _party(_read(batch)) == (THEY, RNC_SELLER)


@pytest.fixture
def space(monkeypatch):
    """Open drafts in memory, each with the read that made it, and the number
    of revisions written on them."""

    drafts, reads, counted = {}, {}, SimpleNamespace(revisions=0)

    def put(event):
        drafts[event.id] = event
        counted.revisions += 1

    def rows(sql, _params=()):
        if "business_rnc" in sql:
            return [{"business_rnc": OWN}]
        if "from public.financial_import_events" in sql:
            return open_drafts.sent(drafts.values())
        return [{"source_id": uuid4()}] if "business_draft_sources" in sql else []

    def held(_tx, ref, *_args):
        return drafts[str(ref.draft_id)]

    monkeypatch.setattr(sources, "require_sources", lambda *_: None)
    monkeypatch.setattr(sources, "attach", lambda *_: None)
    monkeypatch.setattr(mutations, "validate_facts", lambda *_: None)
    monkeypatch.setattr(mutations, "event_at", held)
    monkeypatch.setattr(
        mutations.dossier, "newest_read", lambda _tx, draft, **_: reads.get(str(draft))
    )
    tx = SimpleNamespace(
        context=SimpleNamespace(
            owner_id=str(uuid4()), actor=SimpleNamespace(space_id=uuid4())
        ),
        authorization=SimpleNamespace(provenance=_actor()),
        connection=SimpleNamespace(transaction=nullcontext),
        imports=SimpleNamespace(put_event=put),
        rows=rows,
    )

    def draft(facts: BusinessFacts, *, detected=True, batch=None) -> str:
        event = _event(
            {
                "schema_version": 1,
                "document_type": "recibo",
                "document_type_detected": detected,
                "facts": facts.model_dump(mode="json"),
                "dgii_qr": batch.dgii_qr and batch.dgii_qr.model_dump(mode="json")
                if batch
                else None,
            }
        )
        drafts[event.id] = event
        if batch is not None:
            reads[event.id] = (uuid4(), batch.model_dump(mode="json"))
        return event.id

    counted.tx, counted.draft = tx, draft
    counted.business = lambda draft_id: drafts[draft_id].resolution["business"]
    counted.facts = lambda draft_id: BusinessFacts.model_validate(
        counted.business(draft_id)["facts"]
    )
    return counted


def _set_by_a_person(facts: BusinessFacts, **fiscal: str) -> BusinessFacts:
    return facts.model_copy(
        update={
            "fiscal": facts.fiscal.model_copy(
                update={
                    name: Known(value=value, origin="member_set", source_ids=(uuid4(),))
                    for name, value in fiscal.items()
                }
            )
        }
    )


def test_a_seller_named_again_is_not_a_draft_moved_to_ventas(space):
    """The profile's note counts the drafts that became a Venta, and no other."""

    ours = _batch("B11", (WE, OWN), (THEY, RNC_SELLER))
    sale = _batch("B01", (WE, OWN), (THEY, RNC_SELLER))
    bought = space.draft(_read(ours, own=None), batch=ours)
    sold = space.draft(_read(sale, own=None), batch=sale)

    assert recheck_open_drafts(space.tx) == 1

    assert space.business(sold)["document_type"] == "venta"
    assert space.business(bought)["document_type"] == "recibo"
    assert space.business(bought)["document_type_detected"] is True
    assert _party(space.facts(bought)) == (THEY, RNC_SELLER)


@pytest.mark.parametrize("sold_by", ["issuer", "buyer"])
@pytest.mark.parametrize("qr", [None, (OWN, RNC_SELLER)], ids=["print", "QR"])
def test_the_first_number_gives_the_seller_a_later_read_would(space, sold_by, qr):
    drafts = {}
    for ours, theirs in EVERY_READING:
        we, they = (WE, READS[ours](OWN)), (THEY, READS[theirs](RNC_SELLER))
        batch = _batch("E41", *((they, we) if sold_by == "issuer" else (we, they)), qr)
        drafts[space.draft(_read(batch, own=None), batch=batch)] = (ours, theirs, batch)

    assert recheck_open_drafts(space.tx) == 0
    for draft, (*reading, batch) in drafts.items():
        assert _party(space.facts(draft)) == _party(_read(batch)), reading

    written = space.revisions
    assert recheck_open_drafts(space.tx) == 0
    assert space.revisions == written


@pytest.mark.parametrize("detected", [True, False], ids=["read", "named"])
def test_a_recheck_that_changes_no_party_writes_nothing(space, detected):
    """No stored read reaches the draft, or a person gave the Business's number."""

    ours = _batch("B11", (WE, OWN), (THEY, RNC_SELLER))
    read = _read(ours, own=None)
    unread = space.draft(read, detected=detected)
    corrected = space.draft(
        _set_by_a_person(read, rnc=OWN), detected=detected, batch=ours
    )

    for _ in range(2):
        assert recheck_open_drafts(space.tx) == 0
    assert space.revisions == 0
    assert _party(space.facts(unread)) == _party(space.facts(corrected)) == (WE, OWN)


def test_a_kind_a_person_cleared_stays_cleared_when_the_seller_changes(space):
    ours = _batch("B11", (WE, OWN), (THEY, RNC_SELLER))
    cleared = Unknown(origin="member_set", source_ids=(uuid4(),))
    draft = space.draft(
        _read(ours, own=None).model_copy(update={"kind": cleared}), batch=ours
    )

    recheck_open_drafts(space.tx)

    assert _party(space.facts(draft)) == (THEY, RNC_SELLER)
    assert space.facts(draft).kind == cleared


@pytest.mark.parametrize("named", [True, False], ids=["type named", "type read"])
@pytest.mark.parametrize(
    "read_as,corrected,expected",
    [
        ("B01", "B11", ("recibo", (THEY, RNC_SELLER))),
        ("B11", "B01", ("venta", (THEY, RNC_SELLER))),
    ],
)
def test_a_joined_read_uses_the_number_a_person_corrected(
    space, monkeypatch, named, read_as, corrected, expected
):
    batch = _batch(read_as, (WE, OWN), (THEY, RNC_SELLER))
    draft = space.draft(
        _set_by_a_person(BusinessFacts(fiscal={}), ncf=_number(corrected)),
        detected=not named,
    )
    target = ExistingDraft(draft_id=draft, version=2)
    monkeypatch.setattr(part_upload, "current_target", lambda *_: target)
    monkeypatch.setattr(mutations, "receipt_source", lambda *_: uuid4())

    part_upload.land(
        space.tx, SimpleNamespace(connection_id=uuid4(), actor=_actor()), batch, _draft()
    )

    if named:
        expected = ("recibo", (THEY, RNC_SELLER) if corrected == "B11" else (WE, OWN))
    assert space.business(draft)["document_type"] == expected[0]
    assert space.facts(draft).fiscal.ncf.value == _number(corrected)
    assert _party(space.facts(draft)) == expected[1]
