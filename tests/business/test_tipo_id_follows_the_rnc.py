"""A purchase's 606 Tipo Id is the one its RNC states by its length, on every
read: 1 for a 9-digit RNC, 2 for an 11-digit cédula. A line saved while the
record held the other number never reads «RNC con error» (#2862)."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from uuid import UUID

import pytest
from argus.domain.business.actions.declaration_links import (
    saved_declaration_links,
    written_declaration,
)
from argus.domain.business.amount_inheritance import (
    APPROVED,
    NO_SOURCES,
    inherit_amounts,
    written_from,
)
from argus.domain.business.contracts.dgii import (
    FiscalInput,
    FiscalReview,
    PurchaseDeclaration,
    PurchaseReview,
)
from argus.domain.business.contracts.facts import BusinessFacts, FiscalFacts, Known
from argus.domain.business.dgii_columns import PURCHASE_COLUMNS
from argus.domain.business.dgii_export import line_values
from argus.domain.business.fiscal_identity import (
    cedula_check_digit_ok,
    rnc_check_digit_ok,
)
from argus.domain.business.purchase_review import apply_purchase, declaration_from_facts
from faker import Faker

from tests.business.test_document_type_direction import _event, _review
from tests.business.test_missing_reasons import judged
from tests.dgii import test_606_rule_table as table

fake = Faker("es_MX")
Faker.seed(2862)
#: Made-up numbers whose check digits hold.
RNC = table.rnc(fake.numerify("9#######"))
CEDULA = table.cedula(fake.numerify("##########"))
STATED = {RNC: "1", CEDULA: "2"}
CHANGES = pytest.mark.parametrize(
    ("saved", "now"), [(RNC, CEDULA), (CEDULA, RNC)], ids=["rnc_to_cedula", "cedula_to_rnc"]
)
TIPO_ID = [name for name, _ in PURCHASE_COLUMNS].index("id_type")


def known(value: object) -> Known:
    return Known(value=value, origin="member_set", source_ids=(UUID(int=1),))


def facts(number: str) -> BusinessFacts:
    return BusinessFacts(
        kind=known("expense"),
        currency=known("DOP"),
        amount=known("1180.00"),
        occurred_on=known(date(2026, 10, 5)),
        fiscal=FiscalFacts(rnc=known(number), ncf=known("B0100000123"), itbis=known("180.00")),
    )


def line(number: str):  # noqa: ANN201
    """The 606 line a review of a record holding ``number`` saves."""

    held = facts(number)
    return inherit_amounts(held, declaration_from_facts(held, None), None)


def test_the_numbers_are_valid():
    assert rnc_check_digit_ok(RNC) and cedula_check_digit_ok(CEDULA)
    assert (line(RNC).id_type, line(CEDULA).id_type) == ("1", "2")


@CHANGES
def test_registros_reads_the_tipo_id_of_the_rnc_not_the_saved_one(saved, now):
    subject = table.record(party=now, id_type=STATED[saved])
    row = judged((subject,))
    assert "invalid_rnc" not in row.missing
    assert line_values(subject)[TIPO_ID] == STATED[now]


@CHANGES
@pytest.mark.parametrize("overrides", [(), None], ids=["recorded", "before_overrides"])
@pytest.mark.parametrize("linked", [NO_SOURCES, APPROVED], ids=["open", "approved"])
def test_a_record_shows_the_tipo_id_of_its_rnc(saved, now, overrides, linked):
    """The dossier, a write and an approval all start from ``written_from``."""

    shown = written_from(facts(now), line(saved), overrides, None, linked)
    assert shown.id_type == STATED[now]


@pytest.mark.parametrize("linked", [NO_SOURCES, APPROVED], ids=["open", "approved"])
@pytest.mark.parametrize("number", [RNC, CEDULA], ids=["rnc", "cedula"])
def test_a_tipo_id_a_person_sends_is_dropped(number, linked):
    held = facts(number)
    other = "2" if STATED[number] == "1" else "1"
    _, declared, overrides = written_declaration(
        held,
        line(number),
        lambda stored: apply_purchase(stored, PurchaseReview(id_type=other)),
        (),
        None,
        linked,
        written=("id_type",),
        amount_derived=False,
        unsaved=False,
    )
    stored, _ = saved_declaration_links(
        held, held, declared, (), None, overrides, lambda *_: linked,
        written=True, venta=False, amount_derived=False,
    )
    assert stored.id_type == STATED[number]


@CHANGES
@pytest.mark.parametrize("written", [False, True], ids=["new_fact", "datos_fiscales_save"])
@pytest.mark.parametrize("linked", [NO_SOURCES, APPROVED], ids=["open", "approved"])
def test_a_write_that_changes_the_rnc_saves_its_tipo_id(saved, now, written, linked):
    """Every path that moves a fact saves through ``saved_declaration_links``:
    a person's correction, a read that fills the RNC, an accepted edit."""

    stored, _ = saved_declaration_links(
        facts(saved), facts(now), line(saved), (), None, None, lambda *_: linked,
        written=written, venta=False, amount_derived=False,
    )
    assert stored.id_type == STATED[now]


@CHANGES
def test_a_person_correcting_the_rnc_in_the_dossier_saves_its_tipo_id(monkeypatch, saved, now):
    event = _event("recibo", facts(saved))
    shown = line(saved)
    event.resolution["business"].update(dgii=shown.model_dump(mode="json"), fiscal_overrides=[])
    review = FiscalReview(
        fiscal=FiscalInput(rnc=now, ncf="B0100000123", itbis="180.00"), declaration=shown
    )
    business = _review(monkeypatch, event, None, fiscal_review=review)
    assert business["facts"]["fiscal"]["rnc"]["value"] == now
    assert business["dgii"]["id_type"] == STATED[now]
    approved = replace(
        table.record(party=now), declaration=PurchaseDeclaration.model_validate(business["dgii"])
    )
    assert "invalid_rnc" not in judged((approved,)).missing
