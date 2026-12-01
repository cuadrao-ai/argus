"""A sale's missing data follows the purchase rules. A sale to a final
consumer names no client, so it is not held for a client or an RNC; any other
sale is held for its client with the sale's own words. Registros counts a
sale's missing Tipo de ingreso and Forma de pago as it counts a purchase's
Tipo de gasto and Forma de pago."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
from argus.domain.business.bandeja_group import listo_gaps
from argus.domain.business.contracts.facts import Known, Unknown
from argus.domain.business.fiscal_identity import consumer_final
from argus.domain.business.missing_reasons import REASONS, words
from argus.domain.business.reporting_query import ReportFilters
from faker import Faker

from tests.business.test_bandeja_group import FACTS, LISTO, known
from tests.business.test_business_reporting_query import run
from tests.business.test_registros_export_ready import SEPTEMBER, rows
from tests.business.test_reporting_readiness import judge
from tests.dgii.test_packet import practice_records

LOCALES = Path(__file__).parents[2] / "web" / "public" / "locales"
fake = Faker("es")
CLIENT_RNC = "500000068"
PAYMENT_FORMS = ("cash", "bank", "card", "credit", "gift", "barter", "other_payment")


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
                "fiscal_number": subject.facts.fiscal.ncf.value,
                "counterparty_key": subject.facts.fiscal.rnc.value,
                "counterparty": "selected",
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


def test_a_consumer_sale_still_needs_its_income_type_and_payment_form() -> None:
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
    assert row.missing == ("income_type_missing", "payment_method_missing")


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


def locale(language: str) -> dict:
    return json.loads((LOCALES / language / "common.json").read_text("utf-8"))


@pytest.mark.parametrize(
    ("language", "title", "text"),
    [
        ("es-419", "Falta el cliente", "Escríbelo como aparece en el documento."),
        ("en", "The client is missing", "Enter it as the document shows it."),
    ],
)
def test_the_sale_gap_has_its_own_words(language, title, text) -> None:
    gap = locale(language)["business"]["dossier"]["placeholder"]["gap"]
    assert gap["missing_client"] == {"title": title, "text": text}
    assert gap["missing_client"]["text"] == gap["missing_merchant"]["text"]
    assert REASONS["missing_client"].words == (
        "business.dossier.placeholder.gap.missing_client.title"
    )
    assert REASONS["missing_client"].field == "counterparty"


@pytest.mark.parametrize(
    ("language", "expected"),
    [("es-419", "Falta el tipo de ingreso"), ("en", "Income type is missing")],
)
def test_the_income_type_reason_has_its_words(language, expected) -> None:
    missing = locale(language)["business"]["transactions"]["layout"]["workflow"][
        "missing"
    ]
    assert missing["income_type_missing"] == expected
    assert words("income_type_missing", language) == expected


def test_a_sale_with_its_client_is_listo() -> None:
    draft = standing("venta", "B0100000011", rnc=known(CLIENT_RNC))
    assert isinstance(draft.facts.counterparty, Known)
    assert listo_gaps(draft) == ()
