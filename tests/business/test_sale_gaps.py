"""A sale's missing data follows the purchase rules. A sale to a final
consumer under the DGII limit names no client, so it is not held for a client
or an RNC; from the limit up it is held like any other sale, for its client in
the sale's own words, in the Bandeja and in Registros, as the 607 export holds
it. Registros counts a sale's missing Tipo de ingreso and Forma de pago as it
counts a purchase's Tipo de gasto and Forma de pago."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest
from argus.domain.business.bandeja_group import listo_gaps
from argus.domain.business.contracts.facts import Known, Unknown
from argus.domain.business.dgii_columns import PAYMENT_BUCKETS
from argus.domain.business.dgii_export import line_assessments
from argus.domain.business.fiscal_identity import (
    client_required,
    consumer_final,
    normalized_taxpayer_id,
)
from argus.domain.business.missing_reasons import REASONS, words
from argus.domain.business.reporting_query import ReportFilters
from faker import Faker

from tests.business.test_bandeja_group import FACTS, LISTO, known
from tests.business.test_business_reporting_query import run
from tests.business.test_registros_export_ready import SEPTEMBER, rows
from tests.business.test_reporting_readiness import judge
from tests.dgii.test_packet import packet, practice_records

fake = Faker("es")
CLIENT_RNC = "500000068"
PAYMENT_FORMS = ("cash", "bank", "card", "credit", "gift", "barter", "other_payment")
#: Totals just under the DGII limit for an unnamed consumer sale, at it, and above.
UNDER, AT, ABOVE = "249999.99", "250000.00", "250000.01"
BY_TOTAL = [(UNDER, False), (AT, True), (ABOVE, True)]


def standing(document_type: str, number: str, *, ecf: bool = False, **fiscal):
    """A finished read with every fact but the ones ``fiscal`` blanks, on a
    comprobante ``number`` (an e-CF when ``ecf``)."""

    kind = "income" if document_type == "venta" else "expense"
    numbers = (
        {"ecf": known(number), "ncf": Unknown()}
        if ecf
        else {"ncf": known(number), "ecf": Unknown()}
    )
    facts = FACTS.model_copy(
        update={
            "kind": known(kind),
            "counterparty": known(fake.company()),
            "fiscal": FACTS.fiscal.model_copy(update={**numbers, **fiscal}),
        }
    )
    return replace(LISTO, document_type=document_type, facts=facts)


def no_party(draft):
    return replace(
        draft,
        facts=draft.facts.model_copy(
            update={
                "counterparty": Unknown(),
                "fiscal": draft.facts.fiscal.model_copy(update={"rnc": Unknown()}),
            }
        ),
    )


@pytest.mark.parametrize(
    ("number", "ecf"),
    [("B0200000011", False), ("E320000000011", True)],
    ids=["B02", "E32"],
)
def test_a_consumer_sale_with_no_client_needs_no_client(number, ecf) -> None:
    draft = no_party(standing("venta", number, ecf=ecf))
    assert listo_gaps(draft) == ()


def totalled(draft, total: str):
    return replace(draft, facts=draft.facts.model_copy(update={"amount": known(total)}))


@pytest.mark.parametrize(("total", "held"), BY_TOTAL)
@pytest.mark.parametrize(
    ("number", "ecf"),
    [("B0200000011", False), ("E320000000011", True)],
    ids=["B02", "E32"],
)
def test_a_consumer_sale_asks_for_its_client_from_the_dgii_limit(
    number, ecf, total, held
) -> None:
    draft = totalled(no_party(standing("venta", number, ecf=ecf)), total)
    assert listo_gaps(draft) == (("missing_client", "missing_rnc") if held else ())


@pytest.mark.parametrize("total", [UNDER, AT, ABOVE])
def test_a_consumer_purchase_with_no_supplier_is_held_at_any_total(total) -> None:
    draft = totalled(no_party(standing("recibo", "B0200000011")), total)
    assert listo_gaps(draft) == ("missing_merchant", "missing_rnc")


@pytest.mark.parametrize(
    ("number", "total", "expected"),
    [
        ("B0200000011", UNDER, False),
        ("B0200000011", AT, True),
        ("E320000000011", Decimal(ABOVE), True),
        ("B0200000011", None, False),
        ("B0100000011", "1.00", True),
        ("B0100000011", None, True),
        (None, None, True),
    ],
)
def test_client_required_names_every_sale_but_a_small_consumer_one(
    number, total, expected
) -> None:
    assert client_required(number, total) is expected


def test_a_sale_with_a_client_comprobante_and_no_client_names_the_client() -> None:
    draft = no_party(standing("venta", "B0100000011"))
    assert listo_gaps(draft) == ("missing_client", "missing_rnc")


@pytest.mark.parametrize("number", ["B0200000011", "B0100000011"])
def test_a_purchase_with_no_supplier_names_the_issuer_as_today(number) -> None:
    draft = no_party(standing("recibo", number))
    assert listo_gaps(draft) == ("missing_merchant", "missing_rnc")


def test_a_wrong_rnc_on_a_consumer_sale_is_still_wrong() -> None:
    draft = standing("venta", "B0200000011", rnc=known("12345"))
    assert listo_gaps(draft) == ("invalid_rnc",)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("B0200000011", True),
        ("e320000000011", True),
        ("B0100000011", False),
        ("E310000000011", False),
        ("B0400000011", False),
        ("B32000000011", False),
        (None, False),
        ("", False),
    ],
)
def test_consumer_final_names_b02_and_its_ecf(value, expected) -> None:
    assert consumer_final(value) is expected


def sale(*, income_type, paid: bool):
    """The practice B01 sale, accepted, with its Tipo de ingreso and Forma de
    pago as given."""

    [subject] = [
        record
        for record in practice_records()
        if record.document_type == "venta"
        and record.facts.fiscal.ncf.value.startswith("B01")
    ]
    payment = dict.fromkeys(PAYMENT_FORMS)
    if paid:
        payment["cash"] = subject.amount
    return replace(
        subject,
        declaration=subject.declaration.model_copy(
            update={"income_type": income_type, **payment}
        ),
    )


def registros(records):
    projected = tuple(
        row.model_copy(
            update={
                "family": "sale",
                "fiscal_data": None,
                "fiscal_number": subject.facts.fiscal.ncf.value,
                "counterparty_key": normalized_taxpayer_id(subject.facts.fiscal.rnc.value),
                "counterparty": "selected",
                "gross_amount": subject.amount,
            }
        )
        for row, subject in zip(rows(records), records, strict=True)
    )
    return judge(records, projected)


def answer(judged, ready):
    return run(
        judged,
        ReportFilters(period=SEPTEMBER, record_families=("sale",), ready=ready),
    )


def test_a_sale_missing_its_income_type_and_payment_form_counts_two_missing() -> None:
    [row] = judged = registros((sale(income_type=None, paid=False),))

    assert (row.ready, row.missing) == (
        False,
        ("income_type_missing", "payment_method_missing"),
    )
    assert answer(judged, None).overview.not_ready == 1
    assert [item.row_id for item in answer(judged, False).items] == [row.row_id]
    assert row.reasons["income_type_missing"].words == (
        "business.transactions.layout.workflow.missing.income_type_missing"
    )
    assert row.reasons["income_type_missing"].field == "income_type"


def test_filling_the_income_type_and_payment_form_clears_the_sale() -> None:
    [row] = judged = registros((sale(income_type="1", paid=True),))

    assert (row.ready, row.missing) == (True, ())
    assert answer(judged, None).overview.not_ready == 0
    assert answer(judged, False).matching_count == 0
    assert row.fiscal_data == "complete"


@pytest.mark.parametrize(
    ("income_type", "paid", "missing"),
    [
        ("1", False, ("payment_method_missing",)),
        (None, True, ("income_type_missing",)),
    ],
)
def test_each_missing_sale_answer_counts_on_its_own(income_type, paid, missing) -> None:
    [row] = registros((sale(income_type=income_type, paid=paid),))
    assert (row.ready, row.missing) == (False, missing)
    assert row.fiscal_data == "missing"


def test_a_small_consumer_sale_owes_no_607_detail_answers() -> None:
    [subject] = [
        record
        for record in practice_records()
        if record.document_type == "venta"
        and record.facts.fiscal.ncf.value.startswith("B02")
    ]
    blank = replace(
        subject,
        declaration=subject.declaration.model_copy(
            update={"income_type": None, **dict.fromkeys(PAYMENT_FORMS)}
        ),
    )
    [row] = registros((blank,))
    assert (row.ready, row.fiscal_data, row.missing) == (True, None, ())


def unnamed_consumer_sale(total: str):
    """The practice B02 sale, with no client and its amounts set to ``total``,
    every other answer given."""

    [subject] = [
        record
        for record in practice_records()
        if record.document_type == "venta"
        and record.facts.fiscal.ncf.value.startswith("B02")
    ]
    tax = Decimal("90.00")
    itbis = subject.facts.fiscal.itbis.model_copy(update={"value": str(tax)})
    fiscal = subject.facts.fiscal.model_copy(update={"rnc": Unknown(), "itbis": itbis})
    facts = subject.facts.model_copy(
        update={
            "fiscal": fiscal,
            "amount": subject.facts.amount.model_copy(update={"value": total}),
        }
    )
    payment = {name: total if name == "cash" else "0.00" for name in PAYMENT_BUCKETS}
    return replace(
        subject,
        amount=total,
        facts=facts,
        declaration=subject.declaration.model_copy(
            update={"billed_amount": str(Decimal(total) - tax), **payment}
        ),
    )


@pytest.mark.parametrize(("total", "held"), BY_TOTAL)
def test_registros_shows_the_rnc_of_a_large_consumer_sale_as_missing(total, held) -> None:
    [row] = registros((unnamed_consumer_sale(total),))
    assert (row.ready, row.missing) == ((False, ("missing_rnc",)) if held else (True, ()))


@pytest.mark.parametrize(("total", "held"), BY_TOTAL)
def test_the_607_export_holds_a_large_consumer_sale_for_its_client(total, held) -> None:
    result = packet((unnamed_consumer_sale(total),))
    assert [(x["code"], x["field"]) for x in result.manifest["issues"]] == (
        [("fiscal_fact_required", "id_type"), ("fiscal_identity_required", "rnc")]
        if held
        else []
    )
    assert result.manifest["consumption_summary"]["count"] == int(not held)


def test_an_accepted_purchase_still_shows_its_two_missing() -> None:
    [subject] = [
        record for record in practice_records() if record.document_type == "recibo"
    ][:1]
    blank = replace(
        subject,
        declaration=subject.declaration.model_copy(
            update={"category": None, "payment_method": None}
        ),
    )
    [row] = judge((blank,))
    assert row.missing == ("expense_type_missing", "payment_method_missing")


def test_the_sale_gap_names_its_own_words() -> None:
    assert REASONS["missing_client"].words == (
        "business.dossier.placeholder.gap.missing_client.title"
    )
    assert REASONS["missing_client"].field == "counterparty"


@pytest.mark.parametrize(
    ("language", "expected"),
    [("es-419", "Falta el tipo de ingreso"), ("en", "Income type is missing")],
)
def test_the_income_type_reason_has_its_words(language, expected) -> None:
    assert words("income_type_missing", language) == expected


def test_a_sale_with_its_client_is_listo() -> None:
    draft = standing("venta", "B0100000011", rnc=known(CLIENT_RNC))
    assert isinstance(draft.facts.counterparty, Known)
    assert listo_gaps(draft) == ()


def sale_for_buyer_check(series, with_client, original=None):
    subject = sale(income_type="1", paid=True)
    customer = Faker("es")
    customer.seed_instance(2640)
    amount = "118.00" if original is not None else subject.amount
    identity = (
        original.facts.fiscal.rnc if original is not None else subject.facts.fiscal.rnc
    )
    fiscal = subject.facts.fiscal.model_copy(
        update={
            "ncf": known(f"{series}00000099"),
            "rnc": identity if with_client else Unknown(),
            "itbis": known("18.00")
            if original is not None
            else subject.facts.fiscal.itbis,
        }
    )
    occurred_on = (
        original.occurred_on + timedelta(days=1)
        if original is not None
        else subject.occurred_on
    )
    declaration = {"id_type": "1" if with_client else None}
    if original is not None:
        declaration.update(
            modified_ncf=original.facts.fiscal.ncf.value,
            billed_amount="100.00",
            **dict.fromkeys(PAYMENT_FORMS),
        )
    return replace(
        subject,
        activity_id=customer.uuid4(),
        occurred_on=occurred_on,
        amount=amount,
        facts=subject.facts.model_copy(
            update={
                "amount": known(amount),
                "occurred_on": known(occurred_on),
                "counterparty": known(customer.company()) if with_client else Unknown(),
                "fiscal": fiscal,
            }
        ),
        declaration=subject.declaration.model_copy(update=declaration),
    )


@pytest.mark.parametrize("series", ["B14", "B15", "B16", "B04"])
@pytest.mark.parametrize("with_client", [False, True], ids=["unnamed", "named"])
def test_sales_readiness_asks_for_the_buyer_on_special_sales_and_named_credits(
    series, with_client
) -> None:
    original = sale(income_type="1", paid=True) if series == "B04" else None
    subject = sale_for_buyer_check(series, with_client, original)
    records = (subject,) if original is None else (original, subject)
    *_, row = registros(records)
    draft = standing("venta", subject.facts.fiscal.ncf.value)
    if with_client:
        draft = replace(draft, facts=subject.facts)
    else:
        draft = no_party(draft)
    assert listo_gaps(draft) == (() if with_client else ("missing_client", "missing_rnc"))
    missing = () if with_client else (
        ("missing_rnc", "credit_note_reference") if original else ("missing_rnc",)
    )
    assert (row.ready, row.missing) == (not missing, missing)
    result = packet(records)
    buyer_issues = {
        (issue["code"], issue["field"])
        for issue in result.manifest["issues"]
        if issue["activity_id"] == subject.activity_id
        and issue["field"] in {"rnc", "id_type"}
    }
    assert buyer_issues == (
        set()
        if with_client
        else {("fiscal_fact_required", "id_type"), ("fiscal_identity_required", "rnc")}
    )
    assert (
        any(line[2] == subject.facts.fiscal.ncf.value for line in result.rows["607"])
        == with_client
    )


@pytest.mark.parametrize(("total", "held"), BY_TOTAL)
def test_consumer_credit_uses_the_original_total_in_registros_and_607(
    total, held
) -> None:
    original = unnamed_consumer_sale(total)
    note = sale_for_buyer_check("B04", False, original)
    *_, row = registros((original, note))
    assert (row.ready, row.missing) == ((False, ("missing_rnc",)) if held else (True, ()))
    assessments = line_assessments(
        (original, note), rnc="199990013", captured_on=note.occurred_on,
    )
    assert assessments[note.activity_id].missing == (("missing_rnc",) if held else None)
    lines = packet((original, note)).rows["607"]
    if held:
        assert lines == []
        return
    [line] = lines
    assert line[:4] == (
        "",
        "",
        note.facts.fiscal.ncf.value,
        original.facts.fiscal.ncf.value,
    )


def test_b16_accepts_the_foreign_buyer_identity_reported_in_607() -> None:
    subject = sale_for_buyer_check("B16", True)
    buyer_id = "XZ9876543"
    subject = replace(
        subject,
        facts=subject.facts.model_copy(
            update={
                "fiscal": subject.facts.fiscal.model_copy(update={"rnc": known(buyer_id)})
            }
        ),
        declaration=subject.declaration.model_copy(update={"id_type": "3"}),
    )
    [line] = packet((subject,)).rows["607"]
    assert line[:2] == (buyer_id, "3")
    [row] = registros((subject,))
    assert (row.ready, row.missing) == (True, ())
