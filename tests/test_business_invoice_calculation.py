from decimal import Decimal

import pytest
from argus.domain.business.contracts.invoicing import (
    CustomerInput,
    InvoiceDraft,
    InvoiceItem,
)
from argus.domain.business.invoicing.store import InvoiceError
from argus.domain.business.invoicing.validation import amounts, draft_errors


def item(
    key="1", *, quantity="1", price="100", rate="18", treatment="taxable", discount=""
):
    return InvoiceItem(
        id=key,
        quantity=quantity,
        price=price,
        description=f"Línea {key}",
        tax=rate,
        discount=discount,
        classification="goods",
        tax_treatment=treatment,
    )


def draft(*lines, **values):
    return InvoiceDraft(
        **(
            {
                "issued_on": "2026-12-01",
                "payment_type": "cash",
                "income_type": 1,
                "tax_inclusion": "excluded",
                "items": lines or (item(),),
            }
            | values
        )
    )


def test_round_once_per_rate_after_item_discounts_not_per_line():
    data = draft(
        item("a", price="0.03"),
        item("b", price="0.04", discount="0.01"),
        item("c", price="4.10", quantity="2.5", rate="16", discount="0.25"),
        item("d", price="3.00", rate="0", treatment="exempt"),
    )
    assert amounts(data).model_dump() == {
        "subtotal": "13.32",
        "discount": "0.26",
        "tax": "1.61",
        "total": "14.67",
    }
    from argus.domain.business.invoicing.preparation import fiscal_details
    from argus.domain.business.invoicing.validation import calculate_invoice

    calc = calculate_invoice(data)
    outgoing = fiscal_details(data)
    assert calc.taxable_subtotal == "10.06"
    assert calc.exempt_subtotal == "3.00"
    assert [x.net for x in calc.lines] == ["0.03", "0.03", "10.00", "3.00"]
    assert [line["itemAmount"] for line in outgoing["itemDetails"]] == [0.03, 0.03, 10, 3]
    assert [b.tax for b in calc.tax_buckets] == ["0.01", "1.60", "0.00"]
    assert [(line.indicator, line.tax) for line in calc.lines] == [
        (1, "0.01"),
        (1, "0.00"),
        (2, "1.60"),
        (4, "0.00"),
    ]
    assert sum((Decimal(line.tax) for line in calc.lines), Decimal(0)) == Decimal(
        calc.amounts.tax
    )
    assert outgoing["totals"] == {
        "totalAmount": 14.67,
        "totalTaxedAmount": 10.06,
        "itbisTotal": 1.61,
        "i1AmountTaxed": 0.06,
        "itbisS1": 18,
        "itbis1Total": 0.01,
        "i2AmountTaxed": 10,
        "itbisS2": 16,
        "itbis2Total": 1.6,
        "exemptAmount": 3,
    }
    assert sum((Decimal(x.net) for x in calc.lines), Decimal(0)) + Decimal(
        calc.amounts.tax
    ) == Decimal(calc.amounts.total)


def test_print_itbis_distributes_rounding_within_each_rate_in_saved_line_order():
    from argus.domain.business.invoicing.validation import calculate_invoice

    data = draft(
        item("a", price="0.03"),
        item("b", price="0.03", rate="16"),
        item("c", price="0.03"),
        item("d", price="0.03", rate="16"),
    )
    computed = calculate_invoice(data)
    assert [(line.id, line.tax) for line in computed.lines] == [
        ("a", "0.01"),
        ("b", "0.00"),
        ("c", "0.00"),
        ("d", "0.01"),
    ]
    assert [bucket.tax for bucket in computed.tax_buckets] == ["0.01", "0.01"]
    assert computed.amounts.tax == "0.02"


@pytest.mark.parametrize(
    "kind,price,needs_buyer",
    [
        ("E31", "0.01", True),
        ("E32", "249999.99", False),
        ("E32", "250000", True),
        ("E32", "250000.01", True),
    ],
)
def test_unnamed_buyer_gate_and_projection(kind, price, needs_buyer):
    from argus.domain.business.invoicing.preparation import fiscal_details

    data = draft(item(price=price, rate="0", treatment="exempt"), document_type=kind)
    if not needs_buyer:
        assert draft_errors(data) == {}
        assert "buyer" not in fiscal_details(data)
        return
    assert draft_errors(data) == {
        "customer_input.name": "required",
        "customer_input.tax_id": "required",
    }
    with pytest.raises(InvoiceError) as failure:
        fiscal_details(data)
    assert failure.value.field_errors == draft_errors(data)
    data = data.model_copy(
        update={
            "customer_input": CustomerInput(name="Cliente de prueba", tax_id="131111222")
        }
    )
    assert draft_errors(data) == {}
    assert fiscal_details(data)["buyer"] == {
        "companyName": "Cliente de prueba",
        "rnc": "131111222",
    }


@pytest.mark.parametrize("kind,price", [("E32", "211864.41"), ("E32", "211864.40")])
def test_threshold_uses_final_invoice_not_tax_exclusive_price(kind, price):
    data = draft(item(price=price), document_type=kind)
    assert ("customer_input.tax_id" in draft_errors(data)) is (price == "211864.41")


@pytest.mark.parametrize(
    "rate,treatment,key",
    [
        ("10", "taxable", "tax"),
        ("0", "taxable", "tax_treatment"),
        ("18", "exempt", "tax_treatment"),
        ("16", "exempt", "tax_treatment"),
    ],
)
def test_only_18_16_and_exempt_can_be_issued(rate, treatment, key):
    from argus.domain.business.invoicing.preparation import fiscal_details

    data = draft(item(rate=rate, treatment=treatment))
    with pytest.raises(InvoiceError) as failure:
        fiscal_details(data)
    assert "items.1." + key in failure.value.field_errors


def test_cash_has_no_due_date_and_credit_requires_a_valid_date():
    assert draft_errors(draft()) == {}
    assert draft_errors(draft(payment_type="credit")) == {"due_on": "date"}
    assert draft_errors(draft(payment_type="credit", due_on="2026-11-30")) == {
        "due_on": "due_date"
    }
    assert draft_errors(draft(payment_type="credit", due_on="2026-12-31")) == {}


def test_unit_choice_changes_the_reviewed_and_transmitted_line_only_when_supplied():
    from argus.domain.business.invoicing.preparation import fiscal_details
    from argus.domain.business.invoicing.validation import calculate_invoice

    data = draft()
    assert "unitMeasure" not in fiscal_details(data)["itemDetails"][0]
    for code in (19, 43):
        line = InvoiceItem.model_validate(item().model_dump() | {"unit_measure": code})
        data = draft(line)
        assert calculate_invoice(data).lines[0].unit_measure == code
        assert fiscal_details(data)["itemDetails"][0]["unitMeasure"] == code


def test_projected_sender_keeps_allowed_fiscal_identity_and_excludes_contact_and_credentials(
    faker,
):
    from argus.domain.business.invoicing.preparation import issue_payload

    sender = {
        "rnc": faker.numerify("1########"),
        "companyName": faker.company(),
        "tradename": "Comercio de prueba",
        "address": "Dirección de prueba",
        "branchOffice": "Principal",
        "province": "010000",
        "municipality": "010100",
        "mail": faker.ascii_safe_email(),
        "unexpected": "never transmitted",
    }
    data = draft(customer_input=CustomerInput(email=faker.ascii_safe_email()))
    body = issue_payload(data, number_value="E320000000123", expiry=None, sender=sender)
    assert body["sender"] == {
        k: v for k, v in sender.items() if k not in {"mail", "unexpected"}
    } | {"stampDate": data.issued_on}
    assert "buyer" not in body
    assert "paymentDeadline" not in body["idDoc"]
    assert "sequenceDueDate" not in body["idDoc"]


def test_payload_refuses_a_number_of_another_type_or_raw_location_codes(faker):
    from argus.domain.business.invoicing.preparation import issue_payload

    data = draft()
    seller = {
        "rnc": faker.numerify("1########"),
        "companyName": faker.company(),
        "address": faker.street_address(),
        "province": "DO-01",
        "municipality": "0101",
    }
    with pytest.raises(InvoiceError) as stop:
        issue_payload(data, number_value="E310000000123", expiry=None, sender=seller)
    assert set(stop.value.field_errors) == {
        "document_type",
        "issuer.province",
        "issuer.municipality",
    }


def test_nonzero_lines_can_round_to_half_a_cent_in_different_orders():
    from argus.domain.business.invoicing.preparation import fiscal_details

    items = [
        item("a", quantity="0.50", price="0.01"),
        item("b", quantity="2.50", price="0.01"),
        item("c", quantity="1", price="0.05", discount="0.04"),
    ]
    forward, reverse = [
        fiscal_details(draft(*order)) for order in (items, reversed(items))
    ]
    assert forward["totals"] == reverse["totals"]
    assert forward["totals"]["totalAmount"] == 0.06
    assert forward["totals"]["itbisTotal"] == 0.01
