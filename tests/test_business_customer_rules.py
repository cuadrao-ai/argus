"""A customer's email, phone and tax id follow the one server owner of each rule."""

import json
from pathlib import Path

import cuadrao_shared
import pytest
from argus.domain.business.contracts.invoicing import CustomerInput, InvoiceDraft
from argus.domain.business.fiscal_sandbox.preparation import payload
from argus.domain.business.invoicing.validation import customer_to_save, draft_errors
from argus.domain.business.workspace import BusinessDetailsInput
from argus.domain.email_address import email_valid
from pydantic import ValidationError

from tests import test_business_invoice_editor as editor_fixtures
from tests.fiscal import conftest as fiscal_fixtures

case_factory = fiscal_fixtures.case_factory
draft = editor_fixtures.draft
PHONES = json.loads(
    (Path(__file__).parent / "business/phone_rule_cases.json").read_text("utf-8")
)
EMAILS = json.loads(
    (Path(cuadrao_shared.__file__).parent / "email_address_cases.json").read_text("utf-8")
)


def refused(data: CustomerInput, stored: CustomerInput | None = None) -> dict[str, str]:
    return customer_to_save(data, stored)[1]


@pytest.mark.parametrize("case", PHONES, ids=lambda case: repr(case["input"]))
def test_a_customer_phone_follows_the_business_phone_rule(case):
    saved, errors = customer_to_save(
        CustomerInput(name="Cliente", phone=case["input"]), None
    )
    if not case["input"].strip():
        assert (saved.phone, errors) == ("", {})
    elif case["result"] == "valid":
        assert (saved.phone, errors) == (case["display"], {})
    else:
        assert errors == {"phone": f"phone_{case['result']}"}


@pytest.mark.parametrize("email, valid", EMAILS.items())
def test_every_server_email_check_gives_the_shared_answer(email, valid):
    assert email_valid(email) is valid
    assert refused(CustomerInput(name="Cliente", email=email)) == (
        {} if valid else {"email": "email"}
    )
    if valid:
        assert BusinessDetailsInput(email=email).email == email
    else:
        with pytest.raises(ValidationError, match="invalid_business_email"):
            BusinessDetailsInput(email=email)


@pytest.mark.parametrize(
    "typed, saved",
    [("131-11122-2", "131111222"), ("001-1234567-8", "00112345678"), ("", "")],
)
def test_a_tax_id_typed_with_dashes_is_saved_as_digits(typed, saved):
    customer, errors = customer_to_save(CustomerInput(name="Cliente", tax_id=typed), None)
    assert (customer.tax_id, errors) == (saved, {})


@pytest.mark.parametrize("typed", ["1311112", "13111122A", "000-00000-0"])
def test_a_tax_id_no_owner_accepts_is_refused(typed):
    assert refused(CustomerInput(name="Cliente", tax_id=typed)) == {"tax_id": "tax_id"}


def test_an_older_value_saves_while_nobody_changes_it():
    stored = CustomerInput(
        name="Cliente", email="ana@tienda", phone="555 0142", tax_id="A-1"
    )
    renamed = stored.model_copy(update={"name": "Cliente nuevo"})
    assert customer_to_save(renamed, stored) == (renamed, {})
    changed = renamed.model_copy(update={"phone": "555 0143"})
    assert refused(changed, stored) == {"phone": "phone_length"}


def test_a_draft_with_a_dashed_tax_id_is_issued_with_its_digits(draft, case_factory):
    dashed = draft.model_copy(
        update={
            "customer_input": draft.customer_input.model_copy(
                update={"tax_id": "131-11122-2"}
            )
        }
    )
    assert draft_errors(dashed) == {}
    case = case_factory()
    result = payload(dashed, case, editor_fixtures.issuer(case))
    assert result["buyer"]["rnc"] == "131111222"


def test_an_older_phone_never_blocks_a_draft(draft):
    older = draft.customer_input.model_copy(update={"phone": "555 0142"})
    data = InvoiceDraft(**{**draft.model_dump(), "customer_input": older})
    assert draft_errors(data) == {}
