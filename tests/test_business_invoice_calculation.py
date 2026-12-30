"""The amounts and the request of an invoice that is sent."""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

import pytest
from argus.domain.business.contracts.invoice_issuance import InvoiceIssuer
from argus.domain.business.contracts.invoicing import (
    CustomerInput,
    DeliveryPreparation,
    InvoiceDraft,
    InvoiceItem,
)
from argus.domain.business.invoicing.calculation import (
    calculate_invoice,
    draft_amounts,
    invoice_amounts,
)
from argus.domain.business.invoicing.issuance_policy import ACCEPTED, STAGES
from argus.domain.business.invoicing.issue_payload import (
    NAME_LIMIT,
    checked_calculation,
    issue_payload,
)
from argus.domain.business.invoicing.issue_review import review
from argus.domain.business.invoicing.issue_rows import issuance_view
from argus.domain.business.invoicing.setup import require_issuer
from argus.domain.business.invoicing.store import InvoiceError
from argus.domain.business.ledger import today

from tests.tax_id_support import business_cedula, business_rnc


def item(
    key="1",
    *,
    quantity="1",
    price="100",
    rate="18",
    treatment="taxable",
    discount="",
    classification="goods",
    unit=None,
):
    return InvoiceItem(
        id=key,
        quantity=quantity,
        unit=unit,
        price=price,
        description=f"Línea {key}",
        tax=rate,
        discount=discount,
        classification=classification,
        tax_treatment=treatment,
    )


def draft(*lines, **values):
    return InvoiceDraft(
        **{
            "issued_on": "2026-12-01",
            "due_on": "2026-12-31",
            "payment_type": "cash",
            "income_type": 1,
            "tax_inclusion": "excluded",
            "customer_input": CustomerInput(name="Cliente de prueba"),
            "items": lines or (item(),),
        }
        | values
    )


@pytest.fixture
def seller(faker):
    return InvoiceIssuer(
        rnc=faker.numerify("1########"),
        legal_name=faker.company(),
        trade_name="Comercio de prueba",
        branch="Principal",
        address="Dirección de prueba",
        province_code="DO-01",
        municipality_code="0101",
    )


def outgoing(data, seller, number="E320000000123", expiry=None):
    checked = review(uuid4(), uuid4(), seller, data).representation
    numbered = checked.model_copy(
        update={"number": number, "sequence_expires_on": expiry}
    )
    return numbered, issue_payload(numbered, data, reference="reference")


def test_tax_is_rounded_once_per_rate_and_the_lines_add_up_to_it(seller):
    data = draft(
        item("a", price="0.03"),
        item("b", price="0.04", discount="0.01"),
        item("c", price="4.10", quantity="2.5", rate="16", discount="0.25"),
        item("d", price="3.00", rate="0", treatment="exempt"),
    )
    calculated = calculate_invoice(data)
    assert calculated.amounts.model_dump() == {
        "subtotal": "13.32",
        "discount": "0.26",
        "tax": "1.61",
        "total": "14.67",
    }
    assert (calculated.taxable, calculated.exempt) == ("10.06", "3.00")
    assert [(line.indicator, line.net, line.tax) for line in calculated.lines] == [
        (1, "0.03", "0.01"),
        (1, "0.03", "0.00"),
        (2, "10.00", "1.60"),
        (4, "3.00", "0.00"),
    ]
    assert [(b.indicator, b.base, b.tax) for b in calculated.buckets] == [
        (1, "0.06", "0.01"),
        (2, "10.00", "1.60"),
        (4, "3.00", "0.00"),
    ]
    printed, sent = outgoing(data, seller)
    assert sent["totals"] == {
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
    assert Decimal(printed.totals.total) == Decimal(str(sent["totals"]["totalAmount"]))
    assert [line["itemAmount"] for line in sent["itemDetails"]] == [0.03, 0.03, 10, 3]
    assert sent["itemDetails"][1]["subDiscounts"] == [
        {"subDiscountRate": "$", "subDiscountAmount": 0.01}
    ]


def shown(data):
    return [
        (line.id, line.net, line.tax, line.total)
        for line in draft_amounts(data).line_amounts
    ]


def groups(data):
    amounts = draft_amounts(data)
    return amounts.taxable, amounts.exempt, amounts.tax_buckets


def test_the_amounts_of_the_lines_add_up_to_the_totals():
    data = draft(
        item("a", price="0.03"),
        item("b", price="0.04", discount="0.01"),
        item("c", price="4.10", quantity="2.5", rate="16", discount="0.25"),
        item("d", price="3.00", rate="0", treatment="exempt"),
        # A rate that cannot be sent still has its amounts, like the totals.
        item("e", price="10.00", rate="10"),
    )
    assert shown(data) == [
        ("a", "0.03", "0.01", "0.04"),
        ("b", "0.03", "0.00", "0.03"),
        ("c", "10.00", "1.60", "11.60"),
        ("d", "3.00", "0.00", "3.00"),
        ("e", "10.00", "1.00", "11.00"),
    ]
    amounts = draft_amounts(data).amounts
    assert amounts == invoice_amounts(data)
    taxes, totals = zip(*((line[2], line[3]) for line in shown(data)), strict=True)
    assert str(sum(map(Decimal, taxes))) == amounts.tax
    assert str(sum(map(Decimal, totals))) == amounts.total


def test_a_draft_shows_the_taxable_the_exempt_and_the_tax_groups_that_print(seller):
    data = draft(
        item("a", price="0.03"),
        item("b", price="0.04", discount="0.01"),
        item("c", price="4.10", quantity="2.5", rate="16", discount="0.25"),
        item("d", price="3.00", rate="0", treatment="exempt"),
        item("e", price="5.00", rate="0"),
    )
    taxable, exempt, buckets = groups(data)
    assert (taxable, exempt) == ("15.06", "3.00")
    assert [(b.indicator, b.rate, b.base, b.tax) for b in buckets] == [
        (1, "18", "0.06", "0.01"),
        (2, "16", "10.00", "1.60"),
        (3, "0", "5.00", "0.00"),
        (4, "0", "3.00", "0.00"),
    ]
    printed, _ = outgoing(data, seller)
    assert groups(data) == (
        printed.totals.taxable,
        printed.totals.exempt,
        printed.tax_buckets,
    )


@pytest.mark.parametrize(
    ("line", "totals"),
    [
        (item(price=""), False),
        (item(treatment=None), True),
        (item(rate="10"), True),
        (item(treatment="exempt"), True),
    ],
    ids=["no price", "no treatment", "another rate", "exempt with a tax"],
)
def test_no_tax_group_shows_while_a_line_cannot_be_sent(line, totals):
    data = draft(line, item("b"))
    assert groups(data) == (None, None, ())
    assert (draft_amounts(data).amounts is not None) is totals


def test_no_tax_group_shows_before_there_is_a_line():
    assert groups(draft(items=())) == (None, None, ())


def test_each_rate_is_rounded_on_its_own_base():
    data = draft(item("a", price="0.03"), item("b", price="0.03", rate="16"))
    assert shown(data) == [("a", "0.03", "0.01", "0.04"), ("b", "0.03", "0.00", "0.03")]
    assert invoice_amounts(data).tax == "0.01"


@pytest.mark.parametrize(
    "incomplete",
    [
        item(price=""),
        item(quantity="0"),
        item(rate=""),
        item(price="1", discount="2"),
    ],
)
def test_a_line_with_no_amount_yet_hides_the_totals_and_not_the_other_lines(incomplete):
    data = draft(incomplete, item("b"))
    assert draft_amounts(data).amounts is None
    assert shown(data) == [("b", "100.00", "18.00", "118.00")]


@pytest.mark.parametrize("inclusion", [None, "included"])
def test_no_amount_shows_before_the_person_says_that_the_tax_is_not_included(inclusion):
    data = draft(tax_inclusion=inclusion)
    assert (draft_amounts(data).amounts, shown(data)) == (None, [])


def test_the_order_of_the_lines_never_changes_the_total():
    items = (
        item("a", quantity="0.50", price="0.01"),
        item("b", quantity="2.50", price="0.01"),
        item("c", quantity="1", price="0.05", discount="0.04"),
    )
    forward, reverse = (
        calculate_invoice(draft(*order)).amounts for order in (items, items[::-1])
    )
    assert forward == reverse
    assert (forward.tax, forward.total) == ("0.01", "0.06")


@pytest.mark.parametrize(
    ("lines", "total"),
    [
        ([item(price="10.03")], "11.84"),
        ([item(str(n), price="10.03") for n in range(3)], "35.51"),
        ([item(str(n), price="10.03") for n in range(20)], "236.71"),
    ],
)
def test_a_draft_shows_the_total_that_is_sent(lines, total):
    data = draft(*lines)
    assert invoice_amounts(data).total == total
    assert calculate_invoice(data).amounts == invoice_amounts(data)


@pytest.mark.parametrize(
    ("line", "total"),
    [
        (item(treatment=None), "118.00"),
        (item(rate="10"), "110.00"),
        (item(treatment="exempt"), "118.00"),
    ],
)
def test_a_draft_that_cannot_be_sent_yet_still_shows_its_total(line, total):
    data = draft(line, item("b", price="10"))
    assert invoice_amounts(data).total == f"{Decimal(total) + Decimal('11.80')}"
    assert calculate_invoice(data) is None


def test_a_zero_rate_line_is_taxed_at_zero_and_not_exempt(seller):
    _, sent = outgoing(draft(item(), item("z", rate="0", price="5")), seller)
    assert sent["totals"]["i3AmountTaxed"] == 5
    assert (sent["totals"]["itbisS3"], sent["totals"]["itbis3Total"]) == (0, 0)
    assert "exemptAmount" not in sent["totals"]


@pytest.mark.parametrize(
    ("changes", "errors"),
    [
        ({"currency": "USD"}, {"currency"}),
        ({"payment_type": "free"}, {"payment_type"}),
        ({"payment_type": None}, {"payment_type"}),
        ({"income_type": None}, {"income_type"}),
        ({"tax_inclusion": "included"}, {"tax_inclusion"}),
        ({"notes": "x" * 200, "instructions": "x" * 50}, {"notes", "instructions"}),
        ({"notes": "x" * 200, "terms": "x" * 50}, {"notes", "terms"}),
        ({"terms": "x" * 251}, {"terms"}),
        ({"items": ()}, {"items"}),
        ({"items": (item(rate="10"),)}, {"items.1.tax"}),
        ({"items": (item(treatment="exempt"),)}, {"items.1.tax_treatment"}),
        (
            {"items": (item().model_copy(update={"description": "x" * 81}),)},
            {"items.1.description"},
        ),
        (
            {"customer_input": CustomerInput(name="x" * 151, address="x" * 101)},
            {"customer_input.name", "customer_input.address"},
        ),
    ],
)
def test_every_reason_a_draft_cannot_be_sent_is_named(changes, errors):
    with pytest.raises(InvoiceError) as refusal:
        checked_calculation(draft(**changes))
    assert refusal.value.code == "invoice_not_ready"
    assert set(refusal.value.field_errors) == errors


def test_an_address_to_send_the_invoice_to_does_not_stop_it():
    """Nothing goes to it yet, and the person can no longer see the field."""
    delivery = DeliveryPreparation(to="sin arroba", cc=("tampoco",))
    assert checked_calculation(draft(delivery=delivery))


@pytest.mark.parametrize(
    ("texts", "term", "note"),
    [
        ({"terms": "x" * 15}, "x" * 15, ""),
        ({"terms": "Pago dentro de 15 días"}, None, "Pago dentro de 15 días"),
        (
            {"notes": "Nota", "terms": "Pago dentro de 15 días", "instructions": "Pagar"},
            None,
            "Nota\n\nPago dentro de 15 días\n\nPagar",
        ),
        ({"notes": "x" * 250, "terms": "Contado"}, "Contado", "x" * 250),
    ],
)
def test_terms_that_do_not_fit_their_field_are_printed_in_the_note(
    seller, texts, term, note
):
    _, sent = outgoing(draft(**texts), seller)
    assert sent["idDoc"].get("paymentTerm") == term
    assert sent["config"]["pdf"]["note"] == note


@pytest.mark.parametrize(
    ("kind", "price", "reason"),
    [
        ("E31", "0.01", "required"),
        ("E31", "250000", "required"),
        ("E32", "249999.99", None),
        ("E32", "250000", "required_from_250000"),
        ("E32", "250000.01", "required_from_250000"),
    ],
)
def test_the_buyer_is_identified_when_the_type_or_the_total_asks_for_it(
    seller, kind, price, reason
):
    data = draft(item(price=price, rate="0", treatment="exempt"), document_type=kind)
    number, expiry = f"{kind}0000000123", today()
    if reason:
        wrong = CustomerInput(name="Cliente de prueba", tax_id="123")
        for buyer, why in ((data.customer_input, reason), (wrong, "tax_id")):
            with pytest.raises(InvoiceError) as refusal:
                checked_calculation(data.model_copy(update={"customer_input": buyer}))
            assert refusal.value.field_errors == {"customer_input.tax_id": why}
        buyer = CustomerInput(name="Cliente de prueba", tax_id="131111222")
        data = data.model_copy(update={"customer_input": buyer})
    _, sent = outgoing(data, seller, number, expiry)
    assert sent["buyer"] == {
        "companyName": "Cliente de prueba",
        **({"rnc": "131111222"} if reason else {}),
    }


def test_the_request_names_the_seller_and_carries_no_contact(seller, faker):
    buyer = CustomerInput(
        name="Cliente de prueba",
        tax_id="131111222",
        email=faker.ascii_safe_email(),
        address="Calle Dos 2",
    )
    data = draft(
        customer_input=buyer, terms="30 días", notes="Nota", instructions="Pagar"
    )
    _, sent = outgoing(data, seller)
    assert sent["sender"] == {
        "rnc": seller.rnc,
        "companyName": seller.legal_name,
        "tradename": "Comercio de prueba",
        "branchOffice": "Principal",
        "address": "Dirección de prueba",
        "province": "010000",
        "municipality": "010100",
        "internalInvoiceNumber": "reference",
        "stampDate": "2026-12-01",
    }
    assert sent["buyer"] == {
        "companyName": "Cliente de prueba",
        "rnc": "131111222",
        "address": "Calle Dos 2",
    }
    assert sent["config"] == {"pdf": {"type": "generic", "note": "Nota\n\nPagar"}}
    assert sent["idDoc"] == {
        "encf": "E320000000123",
        "incomeType": 1,
        "paymentType": 1,
        "taxAmountIndicator": 0,
        "paymentTerm": "30 días",
    }
    assert buyer.email not in str(sent)


@pytest.mark.parametrize(
    ("line", "unit"),
    [
        (item(), 43),
        (item(unit=23), 23),
        (item(classification="services"), None),
        (item(classification="services", unit=23), None),
    ],
    ids=["product", "product by unit", "service", "service that kept a unit"],
)
def test_only_a_product_prints_and_sends_a_unit(seller, line, unit):
    printed, sent = outgoing(draft(line), seller)
    assert [line.unit for line in printed.lines] == [unit]
    (detail,) = sent["itemDetails"]
    assert detail.get("unitMeasure", "absent") == ("absent" if unit is None else unit)


def test_a_printed_copy_from_before_the_units_reads_as_null(seller):
    printed, _ = outgoing(draft(), seller)
    kept = printed.model_dump(mode="json")
    for line in kept["lines"]:
        del line["unit"]
    assert [line.unit for line in type(printed).model_validate(kept).lines] == [None]


def test_only_credit_carries_a_due_date(seller):
    cash, cash_sent = outgoing(draft(), seller)
    credit, credit_sent = outgoing(draft(payment_type="credit"), seller)
    assert cash.due_on is None and "paymentDeadline" not in cash_sent["idDoc"]
    assert credit.due_on == credit_sent["idDoc"]["paymentDeadline"] == "2026-12-31"


@pytest.mark.parametrize("expiry", [None, "2026-11-30"])
def test_a_tax_credit_invoice_needs_a_number_that_is_still_valid(seller, expiry):
    buyer = CustomerInput(name="Cliente de prueba", tax_id="131111222")
    data = draft(document_type="E31", customer_input=buyer)
    expiry = expiry and type(today()).fromisoformat(expiry)
    with pytest.raises(InvoiceError) as refusal:
        outgoing(data, seller, "E310000000123", expiry)
    assert refusal.value.field_errors == {"document_type": "sequence_expiry"}


@pytest.mark.parametrize(
    ("kind", "state", "shown"),
    [
        *(("E31", state, state in ACCEPTED) for state in sorted(STAGES)),
        *(("E32", state, False) for state in sorted(ACCEPTED)),
    ],
)
def test_only_an_accepted_tax_credit_invoice_shows_the_last_day_of_its_number(
    seller, kind, state, shown
):
    buyer = CustomerInput(name="Cliente de prueba", tax_id="131111222")
    data = draft(document_type=kind, customer_input=buyer)
    expiry = type(today()).fromisoformat("2028-12-31")
    copy, sent = outgoing(data, seller, f"{kind}0000000123", expiry)
    served = issuance_view(
        {
            "state": state,
            "number": copy.number,
            "diagnostic": None,
            "representation": copy.model_dump(mode="json"),
            "artifacts_ready": False,
            "authority_reason": None,
            "texts": {},
        }
    ).representation
    assert ("sequenceDueDate" in sent["idDoc"]) == (kind == "E31")
    assert served.sequence_expires_on == (expiry if shown else None)
    assert served.number == copy.number


def business_row(faker, **facts):
    return {
        "country": "DO",
        "business_rnc": business_rnc(),
        "business_legal_name": faker.company(),
        "business_legal_name_confirmed_at": faker.date_time(),
        "business_provided_details": {
            "address": "Dirección de prueba",
            "email": faker.ascii_safe_email(),
        },
        "dgii_trade_name": None,
        "branch": None,
        "province_name": None,
        "municipality_name": None,
        **facts,
    }


@pytest.mark.parametrize("country", ["DO", "US"])
def test_only_a_dominican_business_can_send(faker, country):
    row = business_row(faker, country=country)
    if country == "DO":
        assert require_issuer(row).rnc == row["business_rnc"]
        return
    with pytest.raises(InvoiceError) as refusal:
        require_issuer(row)
    assert refusal.value.field_errors == {"rnc": "required"}


@pytest.mark.parametrize("number", [business_rnc, business_cedula, None])
def test_the_issuer_has_the_tax_number_of_the_business_of_either_kind(faker, number):
    row = business_row(faker, business_rnc=number and number())
    if number:
        assert require_issuer(row).rnc == row["business_rnc"]
        return
    with pytest.raises(InvoiceError) as refusal:
        require_issuer(row)
    assert refusal.value.field_errors == {"rnc": "required"}


@pytest.mark.parametrize(
    ("listed", "sent"),
    [
        ("Colmado de prueba", "Colmado de prueba"),
        ("x" * NAME_LIMIT, "x" * NAME_LIMIT),
        ("x" * (NAME_LIMIT + 1), ""),
        (None, ""),
    ],
    ids=["listed", "at the limit", "too long", "not listed"],
)
def test_the_trade_name_is_the_one_of_the_dgii_list_or_none(faker, listed, sent):
    issuer = require_issuer(business_row(faker, dgii_trade_name=listed))
    assert issuer.trade_name == sent
    _, request = outgoing(draft(), issuer)
    assert request["sender"].get("tradename", "") == sent


def test_the_digest_names_this_revision_and_what_was_shown(seller):
    invoice, revision, data = uuid4(), uuid4(), draft()
    digest = review(invoice, revision, seller, data).digest
    assert review(invoice, revision, seller, data).digest == digest
    moved = seller.model_copy(update={"branch": "Otra"})
    others = {
        review(uuid4(), revision, seller, data).digest,
        review(invoice, uuid4(), seller, data).digest,
        review(invoice, revision, moved, data).digest,
    }
    assert len(others | {digest}) == 4


def test_the_digest_covers_the_unit(seller):
    """A unit that changed after the review is something else than what was shown."""
    invoice, revision = uuid4(), uuid4()
    digests = {
        review(invoice, revision, seller, draft(item(unit=unit))).digest
        for unit in (None, 43, 23, 13)
    }
    # A product without a unit shows the default one, so those two are the same.
    assert len(digests) == 3
