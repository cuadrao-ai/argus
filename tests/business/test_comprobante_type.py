"""The record's Tipo de comprobante, and a consumer purchase's place off the
606 (#2865). The type is read from the record's own number on the server; a
purchase on a consumer comprobante (B02, E32) has no 606 answers anywhere:
the dossier's Reporte 606 card and 606 question, Registros and «Lo que ves»,
and no write gives it one."""

from __future__ import annotations

import csv
import io
from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

import pytest
from argus.domain.business.actions import dossier as dossier_actions
from argus.domain.business.actions.marks import (
    draft_marks,
    fiscal_inclusion_available,
    question_606_applies,
)
from argus.domain.business.actions.service import BusinessActions
from argus.domain.business.authority import ActionError
from argus.domain.business.contracts.actions import DecideFiscalInclusion
from argus.domain.business.contracts.dgii import DeclarationSuggestions, PurchaseReview
from argus.domain.business.contracts.dossier import (
    _UNMEASURED_DOSSIER_FIELDS,
    BusinessDossier,
)
from argus.domain.business.contracts.facts import (
    BusinessResolution,
    Known,
    Unknown,
    WholeBusinessShare,
    fiscal_question_applies,
)
from argus.domain.business.fact_blockers import comprobante_type
from argus.domain.business.fiscal_identity import NCF_TYPES
from argus.domain.business.purchase_review import apply_purchase, kept_off_606_purchase
from argus.domain.business.reporting_file import RecordsExport, build_file
from argus.domain.business.reporting_preferences import ReportFilters
from argus.domain.business.reporting_projection import purchase_606
from faker import Faker

from tests.business import test_fiscal_links as links
from tests.business.test_business_reporting_query import run
from tests.business.test_fiscal_marks import _tx as grant
from tests.business.test_records_file import SEPTEMBER, report, row, source
from tests.business.test_review_no_change import review_command  # noqa: F401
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


def _personal(code: str):
    facts = _facts(_number(code), ecf=code.startswith("E"))
    share = Known(value=WholeBusinessShare(kind="none"), origin="member_set", source_ids=(uuid4(),))
    return facts.model_copy(update={"business_share": share})


@pytest.mark.parametrize("code", ["B01", "E31", *CONSUMER])
def test_the_606_question_never_reaches_a_consumer_purchase(code):
    personal = _personal(code)
    accountant = grant(uuid4(), uuid4())
    tx = SimpleNamespace(
        context=SimpleNamespace(actor=SimpleNamespace(space_id=uuid4())),
        rows=lambda *_: [],
        connection=None,
        authorization=None,
    )
    listed = code not in CONSUMER

    assert question_606_applies("recibo", personal) is listed
    assert fiscal_inclusion_available(accountant, "recibo", personal, "open") is listed
    assert draft_marks(tx, uuid4(), "recibo", personal)["fiscal_question_applies"] is listed
    # A sale keeps the facts' own rule: its 607 item is unchanged.
    sale = personal.model_copy(update={"kind": Known(value="income", origin="owner_stated", source_ids=(uuid4(),))})
    assert question_606_applies("venta", sale) is fiscal_question_applies(sale)
    assert question_606_applies("venta", personal) is fiscal_question_applies(personal)


def _numbered(event, resolution, code: str, **facts):  # noqa: ANN001, ANN003
    """The fixture's purchase on a number of ``code``, its saved 606 kept."""

    number = Known(value=_number(code), origin="extracted", source_ids=(uuid4(),))
    side = "ecf" if code.startswith("E") else "ncf"
    fiscal = resolution.facts.fiscal.model_copy(update={"ncf": Unknown(), "ecf": Unknown(), side: number})
    held = resolution.facts.model_copy(update={"fiscal": fiscal, **facts})
    event.resolution["business"] = {
        **resolution.model_dump(mode="json"),
        "facts": held.model_dump(mode="json"),
    }
    return held


ANSWER_WRITES = [
    {"category": "01"},
    {"category": "02", "category_suggested": True},
    {"payment_method": "02"},
    {"paid_on": "2026-09-06"},
]


@pytest.mark.parametrize("code", ["B01", "E31", *CONSUMER])
@pytest.mark.parametrize("answer", ANSWER_WRITES, ids=lambda answer: "-".join(answer))
def test_a_consumer_purchase_refuses_each_606_answer(review_command, code, answer):  # noqa: F811
    review, tx, event, resolution = review_command
    _numbered(event, resolution, code)

    result = review({"purchase": answer})

    if code in CONSUMER:
        assert (result.outcome, result.code) == ("invalid_input", "business_606_not_applicable")
        tx.imports.put_event.assert_not_called()
    else:
        assert result.outcome == "applied", result


def _shown_review(resolution, held, **changes):  # noqa: ANN001, ANN003
    """A Datos fiscales save: the declaration as the review showed it, with ``changes``."""

    declaration = resolution.dgii.model_dump(mode="json")
    number = held.fiscal.ecf.value or held.fiscal.ncf.value
    return {
        "dgii": {
            "fiscal": {
                "rnc": held.fiscal.rnc.value,
                "ncf": number,
                "itbis": held.fiscal.itbis.value,
            },
            "declaration": {**declaration, **changes},
        }
    }


@pytest.mark.parametrize("code", CONSUMER)
def test_a_consumer_purchase_refuses_an_answer_inside_a_whole_declaration(review_command, code):  # noqa: F811
    review, tx, event, resolution = review_command
    held = _numbered(event, resolution, code)

    result = review(_shown_review(resolution, held, payment_method="03"))

    assert (result.outcome, result.code) == ("invalid_input", "business_606_not_applicable")
    tx.imports.put_event.assert_not_called()


@pytest.mark.parametrize("code", CONSUMER)
def test_a_consumer_purchase_keeps_its_stored_answers_through_an_amount_save(review_command, code):  # noqa: F811
    review, tx, event, resolution = review_command
    held = _numbered(event, resolution, code)

    result = review(_shown_review(resolution, held, services_amount="900.00"))

    assert result.outcome == "applied", result
    saved = BusinessResolution.model_validate(
        tx.imports.put_event.call_args.args[0].resolution["business"]
    ).dgii
    assert (saved.category, saved.payment_method) == (
        resolution.dgii.category,
        resolution.dgii.payment_method,
    )
    assert saved.services_amount == "900.00"


@pytest.mark.parametrize("code", ["B01", "E31", *CONSUMER])
def test_a_consumer_purchase_refuses_the_606_question(review_command, code):  # noqa: F811
    _, tx, event, resolution = review_command
    _numbered(
        event,
        resolution,
        code,
        business_share=Known(
            value=WholeBusinessShare(kind="none"), origin="member_set", source_ids=(uuid4(),)
        ),
    )
    tx.authorization.permissions = frozenset({"prepare"})
    service = BusinessActions(None, SimpleNamespace(money=SimpleNamespace(accounts=object())))

    result = service.decide_606(
        tx.context,
        event.id,
        DecideFiscalInclusion(version=event.version, include=True),
        str(uuid4()),
    )

    if code in CONSUMER:
        assert (result.outcome, result.code) == ("invalid_input", "business_606_not_applicable")
        tx.imports.put_event.assert_not_called()
    else:
        assert result.outcome == "applied", result


@pytest.mark.parametrize("code", ["B01", "E31", *CONSUMER])
def test_only_a_purchase_the_606_lists_is_offered_suggested_answers(monkeypatch, code):
    facts = _facts(_number(code), ecf=code.startswith("E"))
    saved = apply_purchase(None, PurchaseReview())
    offered = DeclarationSuggestions.model_validate(
        {"category": {"value": "02", "source": "last_choice"}}
    )
    monkeypatch.setattr(dossier_actions, "offered_suggestions", lambda *args: offered)

    linked = dossier_actions.review_sources(
        SimpleNamespace(), uuid4(), "open", facts, saved, "recibo"
    )

    assert linked.suggestions == (DeclarationSuggestions() if code in CONSUMER else offered)
    if code in CONSUMER:
        with pytest.raises(ActionError, match="suggestion_stale"):
            dossier_actions.review_sources(
                SimpleNamespace(), uuid4(), "open", facts, saved, "recibo", shown=offered
            )
