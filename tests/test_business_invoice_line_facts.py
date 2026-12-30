"""What a line and a text of an invoice take. The shared files own it."""

import json
from pathlib import Path

import cuadrao_shared
import pytest
from argus.domain.business.contracts.invoicing import InvoiceDraft, InvoiceWrite
from argus.domain.business.invoicing.calculation import invoice_amounts
from argus.domain.business.invoicing.issue_payload import checked_calculation
from argus.domain.business.invoicing.validation import draft_errors
from pydantic import ValidationError

from tests.invoice_issuance_support import invoice_draft

SHARED = Path(cuadrao_shared.__file__).parent
FACTS = json.loads((SHARED / "invoice_lines.json").read_text("utf-8"))
CODES, NUMBERS = FACTS["units"]["codes"], FACTS["numbers"]
LARGEST = f"{'9' * NUMBERS['whole_digits']}.{'9' * NUMBERS['decimals']}"
LIMITS = json.loads((SHARED / "invoice_text_limits.json").read_text("utf-8"))
#: What an older draft and customer were saved with. The limits of the file
#: never get smaller than these.
SAVED = {
    "customer": {"name": 200, "tax_id": 32, "address": 500, "phone": 40, "notes": 500},
    "line": {"description": 160},
    "invoice": {
        "lines": 50,
        "terms": 500,
        "instructions": 500,
        "notes": 500,
        "message": 500,
    },
}


@pytest.mark.parametrize(
    "name", ["invoice_lines", "invoice_ready_cases", "invoice_text_limits"]
)
def test_the_app_can_read_the_file_that_the_server_reads(name):
    exports = json.loads((SHARED.parent / "package.json").read_text("utf-8"))["exports"]
    assert exports[f"./{name.replace('_', '-')}.json"] == f"./cuadrao_shared/{name}.json"


def test_what_a_saved_draft_can_hold_never_leaves_the_files():
    assert {43, 13, 6, 31, 32, 34, 23, 21, 24, 15, 26, 41} <= set(CODES)
    assert NUMBERS["whole_digits"] >= 7
    assert NUMBERS["decimals"] >= 2
    assert NUMBERS["max_quantity"] >= 1000
    for group, saved in SAVED.items():
        assert all(LIMITS[group][field] >= size for field, size in saved.items())


@pytest.mark.parametrize(
    ("group", "sent", "saved"),
    [
        ("customer", "name_sent", "name"),
        ("line", "description_sent", "description"),
        ("invoice", "payment_term_sent", "terms"),
        ("invoice", "printed_note_sent", "notes"),
    ],
)
def test_a_send_takes_no_text_longer_than_a_draft_saves(group, sent, saved):
    assert 0 < LIMITS[group][sent] <= LIMITS[group][saved]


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


@pytest.mark.parametrize("rate", FACTS["itbis_rates"])
def test_a_line_can_go_out_with_each_rate_that_the_app_offers(rate):
    """A rate without an e-CF code cannot be sent."""
    (line,) = invoice_draft().items
    facts = {"quantity": "1", "price": "100", "tax": str(rate), "discount": ""}
    data = invoice_draft(items=(line.model_copy(update=facts),))
    (group,) = checked_calculation(data).buckets
    assert (group.rate, group.base, group.tax) == (str(rate), "100.00", f"{rate}.00")


def test_an_exempt_line_prints_and_goes_out_with_the_code_that_the_app_reads():
    (line,) = invoice_draft().items
    facts = {"tax": "0", "tax_treatment": "exempt"}
    calculated = checked_calculation(
        invoice_draft(items=(line.model_copy(update=facts),))
    )
    assert calculated.lines[0].indicator == FACTS["exempt_indicator"]
    assert calculated.exempt == calculated.amounts.total


def holding(group: str, field: str, size: int) -> dict:
    """A draft whose field of that group has this size."""
    if field == "lines":
        return {"items": [{"id": str(position)} for position in range(size)]}
    value = {field: "x" * size}
    if group == "customer":
        return {"customer_input": value}
    if group == "line":
        return {"items": [{"id": "1", **value}]}
    return {"delivery": value} if field == "message" else value


@pytest.mark.parametrize(
    ("group", "field"), [(group, field) for group in SAVED for field in SAVED[group]]
)
def test_the_server_takes_a_text_up_to_the_limit_of_the_file(group, field):
    limit = LIMITS[group][field]
    InvoiceDraft.model_validate(holding(group, field, limit))
    with pytest.raises(ValidationError, match="too_long"):
        InvoiceDraft.model_validate(holding(group, field, limit + 1))
