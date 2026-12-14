from dataclasses import replace
from datetime import date

import pytest
from argus.domain.business.dgii_line import hard_rejects
from argus.domain.business.dgii_validation import record_issues
from argus.domain.business.fiscal_identity import (
    NCF_TYPES,
    consumer_final,
    credit_original,
    kept_off_606,
    ncf_code,
    ncf_kind,
    note_kind,
)
from argus.domain.business.rnc_registry import UnknownRncRegistry
from faker import Faker

from tests.dgii.test_packet import practice_records

FILER = "199990013"
PURCHASE_606 = {
    "B01", "B03", "B04", "B11", "B13", "B14", "B15", "B17",
    "E31", "E33", "E34", "E41", "E43", "E44", "E45", "E47",
}  # fmt: skip
SALE_607 = {"B01", "B02", "B04", "B14", "B15", "B16"}
FILER_IS_SUPPLIER = {"B13", "B17", "E43", "E47"}


@pytest.fixture
def fake():
    result = Faker()
    result.seed_instance(2865)
    return result


def number(code: str, fake: Faker) -> str:
    return code + fake.numerify("#" * (8 if code[0] == "B" else 10))


def with_fiscal(record, *, ncf=None, rnc=None):
    fiscal = record.facts.fiscal
    if ncf is not None:
        fiscal = fiscal.model_copy(
            update={"ncf": fiscal.ncf.model_copy(update={"value": ncf})}
        )
    if rnc is not None:
        fiscal = fiscal.model_copy(
            update={"rnc": fiscal.rnc.model_copy(update={"value": rnc})}
        )
    return replace(record, facts=record.facts.model_copy(update={"fiscal": fiscal}))


def codes(issues) -> set[str]:
    return {issue["code"] for issue in issues}


def test_the_table_lists_every_type_dgii_defines():
    assert set(NCF_TYPES) == {
        "B01", "B02", "B03", "B04", "B11", "B12", "B13", "B14", "B15", "B16", "B17",
        "E31", "E32", "E33", "E34", "E41", "E43", "E44", "E45", "E46", "E47",
    }  # fmt: skip


@pytest.mark.parametrize("code", sorted(NCF_TYPES))
def test_a_number_reads_its_row_however_it_was_typed(code, fake):
    value = number(code, fake)

    for typed in (value, value.lower(), f"  {value}\n"):
        assert ncf_code(typed) == code
        assert ncf_kind(typed) is NCF_TYPES[code]
    assert consumer_final(value) is (code in {"B02", "E32"})
    assert kept_off_606(value) is consumer_final(value)


@pytest.mark.parametrize(
    "value", [None, "", "B01", "B0100", "E310000000", "X0100000001", "B01-0000001"]
)
def test_a_malformed_number_has_no_type(value):
    assert ncf_code(value) is None
    assert ncf_kind(value) is None
    assert note_kind(value) is None
    assert not consumer_final(value)
    assert not credit_original(value)


@pytest.mark.parametrize("code", ["B05", "B21", "E35", "E99"])
def test_a_code_dgii_does_not_define_has_a_code_and_no_row(code, fake):
    value = number(code, fake)

    assert ncf_code(value) == code
    assert ncf_kind(value) is None


@pytest.mark.parametrize("code", sorted(NCF_TYPES))
def test_the_606_and_607_checks_ask_the_table(code, fake):
    records = practice_records()
    purchase, sale = records[0], records[4]
    value = number(code, fake)

    purchase_issues = codes(
        record_issues(with_fiscal(purchase, ncf=value), {}, filer_identity=FILER)
    )
    filer_purchase = codes(
        record_issues(
            with_fiscal(purchase, ncf=value, rnc=FILER), {}, filer_identity=FILER
        )
    )
    sale_issues = codes(
        record_issues(with_fiscal(sale, ncf=value), {}, filer_identity=FILER)
    )
    no_rnc = codes(
        hard_rejects(with_fiscal(purchase, ncf=value, rnc=""), UnknownRncRegistry())
    )

    assert ("fiscal_ncf_unsupported" not in purchase_issues) is (code in PURCHASE_606)
    assert ("fiscal_ncf_unsupported" not in sale_issues) is (code in SALE_607)
    assert ("fiscal_supplier_must_match_filer" in purchase_issues) is (
        code in FILER_IS_SUPPLIER
    )
    assert "fiscal_supplier_must_match_filer" not in filer_purchase
    assert ("fiscal_b01_rnc_required" in no_rnc) is (code == "B01")


def test_notes_and_credit_originals_read_the_type_digits_in_either_series(fake):
    assert {
        code: note_kind(number(code, fake)) for code in ("B03", "E33", "B04", "E34")
    } == {
        "B03": "debit",
        "E33": "debit",
        "B04": "credit",
        "E34": "credit",
    }
    assert note_kind(number("B33", fake)) == "debit"
    assert note_kind(number("E04", fake)) == "credit"
    assert credit_original(number("B01", fake)) and credit_original(number("E31", fake))
    assert credit_original(number("B31", fake)) and credit_original(number("E01", fake))
    assert not credit_original(number("B02", fake))


@pytest.mark.parametrize("code", sorted(NCF_TYPES))
def test_a_606_credit_note_modifies_only_a_credit_original(code, fake):
    records = practice_records()
    original = with_fiscal(records[0], ncf=number(code, fake))
    credit = records[3]
    credit = replace(
        credit,
        declaration=credit.declaration.model_copy(
            update={"modified_ncf": original.facts.fiscal.ncf.value}
        ),
    )

    issues = codes(
        record_issues(
            credit,
            {str(credit.declaration.purchase_activity_id): original},
            filer_identity=FILER,
            period_end=date(2026, 9, 30),
        )
    )

    assert ("fiscal_credit_original_unsupported" in issues) is (
        code not in {"B01", "E31"}
    )
