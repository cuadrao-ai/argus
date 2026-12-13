"""The record's Tipo de comprobante, and a consumer purchase's place off the
606 (#2865). The type is read from the record's own number on the server; a
purchase on a consumer comprobante (B02, E32) has no 606 answers anywhere:
the dossier's Reporte 606 card, Registros and «Lo que ves»."""

from __future__ import annotations

import csv
import io
from dataclasses import replace

import pytest
from argus.domain.business.contracts.dossier import (
    _UNMEASURED_DOSSIER_FIELDS,
    BusinessDossier,
)
from argus.domain.business.contracts.facts import Unknown
from argus.domain.business.fact_blockers import comprobante_type
from argus.domain.business.fiscal_identity import NCF_TYPES
from argus.domain.business.purchase_review import kept_off_606_purchase
from argus.domain.business.reporting_file import RecordsExport, build_file
from argus.domain.business.reporting_preferences import ReportFilters
from argus.domain.business.reporting_projection import purchase_606
from faker import Faker

from tests.business import test_fiscal_links as links
from tests.business.test_business_reporting_query import run
from tests.business.test_records_file import SEPTEMBER, report, row, source
from tests.dgii.test_606_review_and_rnc import VALID, purchase, supplier, with_ncf

fake = Faker()
fake.seed_instance(2865)
CONSUMER = ("B02", "E32")


def _number(code: str) -> str:
    return code + fake.numerify("#" * (8 if code.startswith("B") else 10))


def _facts(number: str | None, *, ecf: bool = False):
    facts = links.read(ncf=number or "")
    if number is None:
        fiscal = facts.fiscal.model_copy(update={"ncf": Unknown()})
        return facts.model_copy(update={"fiscal": fiscal})
    if not ecf:
        return facts
    fiscal = facts.fiscal.model_copy(update={"ecf": facts.fiscal.ncf, "ncf": Unknown()})
    return facts.model_copy(update={"fiscal": fiscal})


@pytest.mark.parametrize("code", sorted(NCF_TYPES))
def test_every_listed_type_is_the_code_of_the_records_own_number(code):
    number = _number(code)

    assert comprobante_type(_facts(number)) == code
    assert comprobante_type(_facts(f"  {number.lower()} ")) == code


@pytest.mark.parametrize("code", ["E31", "E32", "E46"])
def test_an_e_cf_names_the_type_as_an_ncf_does(code):
    assert comprobante_type(_facts(_number(code), ecf=True)) == code


@pytest.mark.parametrize(
    "number",
    [
        None,
        "",
        "B01",
        "E3200001",
        "X0100000001",
        "B0100000001234",
        "B0500000001",
        "B1800000001",
        "E3000000000001",
        "E9900000000001",
    ],
    ids=["none", "blank", "code-only", "short", "series", "long", "b05", "b18", "e30", "e99"],
)
def test_no_number_a_malformed_one_or_an_unlisted_code_has_no_type(number):
    assert comprobante_type(_facts(number)) is None


@pytest.mark.parametrize("code", sorted(NCF_TYPES))
def test_only_a_consumer_purchase_is_kept_off_the_606(code):
    facts = _facts(_number(code))

    assert kept_off_606_purchase("recibo", facts) is (code in CONSUMER)
    assert kept_off_606_purchase("venta", facts) is False


def test_a_purchase_with_no_number_is_not_a_consumer_one():
    assert kept_off_606_purchase("recibo", _facts(None)) is False


def _approved(code: str):
    return with_ncf(supplier(purchase(), VALID), _number(code))


@pytest.mark.parametrize("code", ["B01", "E31", *CONSUMER])
def test_registros_holds_no_606_answers_for_a_consumer_purchase(code):
    approved = _approved(code)
    answers = purchase_606(approved, approved.facts)

    if code in CONSUMER:
        assert answers is None
    else:
        assert answers is not None


@pytest.mark.parametrize("code", CONSUMER)
def test_registros_never_counts_a_consumer_purchases_answers_as_missing(code):
    blank = replace(
        _approved(code),
        declaration=_approved(code).declaration.model_copy(
            update={"category": None, "payment_method": None}
        ),
    )
    listed = replace(
        _approved("B01"),
        declaration=_approved("B01").declaration.model_copy(
            update={"category": None, "payment_method": None}
        ),
    )
    rows = tuple(
        row(fake, dgii_606=purchase_606(record, record.facts))
        for record in (blank, listed)
    )
    answer = run(rows, ReportFilters(period=SEPTEMBER, expense_types=("missing",)))

    assert answer.matching_count == 1
    assert [found.dgii_606 for found in answer.items] == [rows[1].dgii_606]


@pytest.mark.parametrize("code", CONSUMER)
def test_lo_que_ves_writes_no_aplica_for_a_consumer_purchases_answers(code):
    approved = _approved(code)
    record = row(fake, dgii_606=purchase_606(approved, approved.facts))
    export = RecordsExport(
        report=report(),
        mode="table",
        columns=("expense_type", "payment_form"),
        format="csv",
    )

    header, values = csv.reader(
        io.StringIO(build_file(source(record), export).content.decode("utf-8-sig"))
    )

    cells = dict(zip(header, values, strict=True))
    assert (cells["Tipo de gasto"], cells["Forma de pago"]) == ("No aplica", "No aplica")


def test_the_type_and_the_606_hold_are_on_the_dossier_and_out_of_the_model_view():
    fields = BusinessDossier.model_fields

    assert fields["comprobante_type"].default is None
    assert fields["kept_off_606"].default is False
    assert _UNMEASURED_DOSSIER_FIELDS["comprobante_type"] is True
    assert _UNMEASURED_DOSSIER_FIELDS["kept_off_606"] is True
