"""The units and the numbers that a line of an invoice takes. One file owns them."""

import json
from pathlib import Path

import cuadrao_shared
import pytest
from argus.domain.business.contracts.invoicing import InvoiceDraft, InvoiceWrite
from argus.domain.business.invoicing.calculation import invoice_amounts
from argus.domain.business.invoicing.validation import draft_errors

SHARED = Path(cuadrao_shared.__file__).parent
FACTS = json.loads((SHARED / "invoice_lines.json").read_text("utf-8"))
CODES, NUMBERS = FACTS["units"]["codes"], FACTS["numbers"]
LARGEST = f"{'9' * NUMBERS['whole_digits']}.{'9' * NUMBERS['decimals']}"


def test_the_app_can_read_the_file_that_the_server_reads():
    exports = json.loads((SHARED.parent / "package.json").read_text("utf-8"))["exports"]
    assert exports["./invoice-lines.json"] == "./cuadrao_shared/invoice_lines.json"


def test_what_a_saved_draft_can_hold_never_leaves_the_file():
    assert {43, 13, 6, 31, 32, 34, 23, 21, 24, 15, 26, 41} <= set(CODES)
    assert NUMBERS["whole_digits"] >= 7
    assert NUMBERS["decimals"] >= 2
    assert NUMBERS["max_quantity"] >= 1000


def test_each_unit_is_a_code_that_the_fiscal_service_knows():
    assert all(1 <= code <= 62 for code in CODES)
    assert len(CODES) == len(set(CODES))
    assert FACTS["units"]["default"] in CODES


def saved_line(**facts) -> dict:
    """The line as it is stored, answered and put in the digest of its request."""
    body = InvoiceWrite.model_validate({"data": {"items": [{"id": "1", **facts}]}})
    (line,) = body.model_dump(mode="json")["data"]["items"]
    return line


@pytest.mark.parametrize("unit", CODES)
def test_a_line_keeps_the_unit_it_was_given(unit):
    assert saved_line(unit=unit)["unit"] == unit


def test_a_line_with_a_null_unit_is_a_line_without_one():
    """The app of today refuses a line with a null there."""
    assert "unit" not in saved_line(unit=None)
    assert saved_line(unit=None) == saved_line()


@pytest.mark.parametrize(
    ("field", "value", "reason"),
    [
        ("price", LARGEST, None),
        ("price", "9" + LARGEST, "decimal"),
        ("price", LARGEST + "9", "decimal"),
        ("quantity", str(NUMBERS["max_quantity"]), None),
        ("quantity", f"{NUMBERS['max_quantity']}.01", "quantity"),
        ("quantity", "0", "quantity"),
    ],
)
def test_the_server_checks_a_line_with_the_numbers_of_the_file(field, value, reason):
    line = {"id": "1", "quantity": "1", "price": "1", "tax": "0", field: value}
    data = InvoiceDraft.model_validate({"items": [line], "tax_inclusion": "excluded"})
    assert draft_errors(data).get(f"items.1.{field}") == reason
    assert (invoice_amounts(data) is None) is (reason is not None)
