"""Whether a draft is ready to send. The app runs the same table of cases."""

import copy
import json
from pathlib import Path

import cuadrao_shared
import pytest
from argus.domain.business.contracts.invoicing import InvoiceDraft
from argus.domain.business.invoicing.calculation import printed_unit
from argus.domain.business.invoicing.issue_payload import checked_calculation
from argus.domain.business.invoicing.store import InvoiceError
from argus.domain.business.invoicing.validation import draft_errors

TABLE = json.loads(
    (Path(cuadrao_shared.__file__).parent / "invoice_ready_cases.json").read_text("utf-8")
)
CASES = TABLE["cases"]
TOO_LONG = [
    case
    for case in CASES
    if any(reason.startswith("provider_") for reason in case["errors"].values())
]


def named(case: dict) -> str:
    return case["case"]


def holder(data: dict, path: str) -> tuple[dict, str]:
    """The part of a draft that holds a field, by the name the server gives it."""
    *parents, field = path.split(".")
    if parents[:1] == ["items"]:
        return next(line for line in data["items"] if line["id"] == parents[1]), field
    return (data[parents[0]] if parents else data), field


def drafted(case: dict) -> InvoiceDraft:
    """The ready draft of the table, with what the case changes."""
    data = copy.deepcopy(TABLE["draft"]) | case.get("with", {})
    data["customer_input"] |= case.get("customer", {})
    for line in data["items"]:
        line |= case.get("line", {})
    for path, size in case.get("letters", {}).items():
        part, field = holder(data, path)
        part[field] = "x" * size
    return InvoiceDraft.model_validate(data)


def refused(data: InvoiceDraft) -> dict[str, str]:
    try:
        checked_calculation(data)
    except InvoiceError as refusal:
        return refusal.field_errors
    return {}


@pytest.mark.parametrize("case", CASES, ids=named)
def test_the_review_answers_each_case_of_the_table(case):
    assert refused(drafted(case)) == case["errors"]


@pytest.mark.parametrize("case", TOO_LONG, ids=named)
def test_a_text_too_long_to_send_is_said_before_the_review(case):
    """A draft saves with it, and its answer names the field."""
    assert draft_errors(drafted(case)) == case["errors"]


@pytest.mark.parametrize(
    "case", [case for case in CASES if "prints_unit" in case], ids=named
)
def test_a_line_prints_the_unit_of_the_table(case):
    (line,) = drafted(case).items
    assert printed_unit(line) == case["prints_unit"]
