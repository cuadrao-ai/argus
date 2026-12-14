"""On real Postgres: the number agrees with its document (#2865). A person's
edit to another comprobante type than the receipt's QR or its read raises
``ncf_type_differs`` on the next read; the Bandeja needs attention and the
accept names the gap. Against the QR the 606 holds the accepted record;
against the read nothing holds it. Other digits of the same type are a fix."""

from __future__ import annotations

from urllib.parse import urlencode
from uuid import uuid4

from argus.domain.business.actions.listos import draft_standings
from argus.domain.business.contracts.actions import ReviewDraft
from argus.domain.business.contracts.dgii import FiscalReview, PurchaseReview
from argus.domain.business.dgii_columns import COLUMNS
from argus.domain.business.purchase_review import ANSWERS_606, apply_purchase
from argus.domain.business.reporting_query import ReportRequest
from argus.domain.business.reporting_store import read_report
from argus.domain.business.transactions import transaction
from argus.domain.ingestion.documents.dgii_qr import parse_dgii_url

from tests.test_business_approval_fiscal_postgres import (
    SUPPLIER,
    actions,  # noqa: F401
    approve,
    colmado,
    lines_606,
    pytestmark,  # noqa: F401
    receipt_draft,
    reviewed,
    saved_declaration,
    shared_actions,  # noqa: F401
    users,  # noqa: F401
)

READ = "E310000000011"
SAME_TYPE = "E310000000012"
OTHER_TYPE = "E450000000013"
CONSUMER = "E320000000014"


def qr(encf: str):
    query = urlencode(
        {"RncEmisor": SUPPLIER, "ENCF": encf, "MontoTotal": "1180.00", "CodigoSeguridad": "AbC123"}
    )
    return parse_dgii_url(f"https://fc.dgii.gov.do/eCF/ConsultaTimbreFC?{query}")


def read_e_cf(service, context, *, with_qr: bool):
    receipt = colmado(ncf=None, ecf=READ)
    return receipt_draft(service, context, receipt, "DOP", dgii_qr=qr(READ) if with_qr else None)


def edit_number(service, context, draft, version, number, **answers):
    """A person keys the number in place of the read one."""

    return reviewed(
        service,
        context,
        draft,
        version,
        dgii={
            "fiscal": {"rnc": SUPPLIER, "ncf": number, "itbis": "180.00"},
            "declaration": saved_declaration(
                **{
                    "category": "09",
                    "services_amount": "0.00",
                    "goods_amount": "1000.00",
                    **answers,
                }
            ),
        },
    )


def flags(view):
    return [(flag.code, flag.confirm) for flag in view.review_flags]


def shown_606_answers(service, context, draft):
    """The 606 answers the review shows: a write that gives none sends them back."""

    shown = service.dossier(context, draft).dgii or apply_purchase(None, PurchaseReview())
    return {name: getattr(shown, name) for name in ANSWERS_606}


def listed_flags(service, context, draft):
    """The flags the Bandeja list judges the draft by."""

    with transaction(service.authority, context) as tx:
        [standing] = draft_standings(tx, [tx.imports.event(str(draft))]).values()
    return [(flag.code, flag.confirm) for flag in standing.flags]


def test_a_read_receipt_agrees_with_its_document(actions):  # noqa: F811
    service, context = actions
    for with_qr in (True, False):
        draft, _ = read_e_cf(service, context, with_qr=with_qr)
        view = service.dossier(context, draft)
        assert view.facts.fiscal.ecf.value == READ
        assert "ncf_type_differs" not in dict(flags(view))


def test_another_type_than_the_qr_holds_the_accepted_record_off_the_606(actions):  # noqa: F811
    service, context = actions
    draft, version = read_e_cf(service, context, with_qr=True)
    assert service.dossier(context, draft).dgii_qr is not None

    version = edit_number(service, context, draft, version, OTHER_TYPE)
    view = service.dossier(context, draft)
    assert ("ncf_type_differs", True) in flags(view)
    assert "review_flag" in view.listo_gaps
    assert view.bandeja_group.group == "attention"

    assert approve(service, context, draft, version).outcome == "applied"
    lines, issues = lines_606(service, context)
    assert lines == []
    assert "fiscal_ncf_type_differs" in {issue["code"] for issue in issues}
    accepted = service.dossier(context, draft)
    assert "invalid_ncf" in accepted.missing
    # The e-CF row of the accepted record reads these two facts (#2879).
    assert accepted.reasons["invalid_ncf"].field == "ncf"
    assert ("ncf_type_differs", True) in flags(accepted)


def test_other_digits_of_the_qrs_type_raise_nothing_and_keep_the_606_line(actions):  # noqa: F811
    service, context = actions
    draft, version = read_e_cf(service, context, with_qr=True)

    version = edit_number(service, context, draft, version, SAME_TYPE)
    assert "ncf_type_differs" not in dict(flags(service.dossier(context, draft)))

    assert approve(service, context, draft, version).outcome == "applied"
    lines, issues = lines_606(service, context)
    assert len(lines) == 1
    assert "fiscal_ncf_type_differs" not in {issue["code"] for issue in issues}


def test_another_type_than_the_read_is_a_gap_the_accept_clears(actions):  # noqa: F811
    service, context = actions
    draft, version = read_e_cf(service, context, with_qr=False)

    version = edit_number(service, context, draft, version, OTHER_TYPE)
    view = service.dossier(context, draft)
    assert ("ncf_type_differs", False) in flags(view)
    assert ("ncf_type_differs", False) in listed_flags(service, context, draft)
    assert "review_flag" in view.listo_gaps

    assert approve(service, context, draft, version).outcome == "applied"
    accepted = service.dossier(context, draft)
    assert accepted.listo_gaps == ()
    assert "invalid_ncf" not in accepted.missing


def test_a_new_edit_to_the_number_is_judged_again(actions):  # noqa: F811
    service, context = actions
    draft, version = read_e_cf(service, context, with_qr=False)

    version = edit_number(service, context, draft, version, OTHER_TYPE)
    assert ("ncf_type_differs", False) in flags(service.dossier(context, draft))

    edit_number(service, context, draft, version, SAME_TYPE)
    view = service.dossier(context, draft)
    assert view.facts.fiscal.ecf.value == SAME_TYPE
    assert "ncf_type_differs" not in dict(flags(view))


def registros_row(service, context, draft, **filters):
    """The record's Registros row, None when the filters leave it out."""

    rows = read_report(service.authority, context, ReportRequest(filters=filters)).items
    return next((row for row in rows if str(row.draft_id) == str(draft)), None)


def correct_number(service, context, draft, number, **answers):
    """A person fixes the accepted record's number. Their review sends the 606
    as it shows it, its ITBIS included, with the answers they give."""

    view = service.dossier(context, draft)
    result = service.review(
        context,
        draft,
        ReviewDraft(
            version=view.version,
            dgii=FiscalReview.model_validate(
                {
                    "fiscal": {
                        "rnc": SUPPLIER,
                        "ncf": number,
                        "itbis": view.facts.fiscal.itbis.value,
                    },
                    "declaration": {**view.dgii.model_dump(), **answers},
                }
            ),
        ),
        str(uuid4()),
    )
    assert result.outcome == "applied", result


def test_a_consumer_number_its_qr_calls_a_credit_is_held_until_fixed(actions):  # noqa: F811
    service, context = actions
    receipt = colmado(ncf=None, ecf=CONSUMER)
    draft, version = receipt_draft(service, context, receipt, "DOP", dgii_qr=qr(READ))
    view = service.dossier(context, draft)
    assert view.facts.fiscal.ecf.value == READ
    assert "ncf_type_differs" not in dict(flags(view))

    # A consumer number takes no 606 answer, so the person's edit gives none.
    answers = shown_606_answers(service, context, draft)
    version = edit_number(service, context, draft, version, CONSUMER, **answers)
    assert ("ncf_type_differs", True) in flags(service.dossier(context, draft))
    assert ("ncf_type_differs", True) in listed_flags(service, context, draft)

    assert approve(service, context, draft, version).outcome == "applied"
    row = registros_row(service, context, draft)
    assert (row.ready, row.missing) == (False, ("invalid_ncf",))
    assert registros_row(service, context, draft, ready=False) is not None
    assert service.dossier(context, draft).missing == ("invalid_ncf",)
    lines, issues = lines_606(service, context)
    assert lines == []
    assert [issue["code"] for issue in issues] == ["fiscal_ncf_type_differs"]

    # As a credit number the record is a 606 line, and it never had the answers.
    correct_number(service, context, draft, READ)
    assert "ncf_type_differs" not in dict(flags(service.dossier(context, draft)))
    row = registros_row(service, context, draft)
    assert (row.ready, row.missing) == (False, ("expense_type_missing", "payment_method_missing"))
    assert service.dossier(context, draft).missing == row.missing

    correct_number(service, context, draft, READ, category="09", payment_method="03")
    row = registros_row(service, context, draft)
    assert (row.ready, row.missing) == (True, ())
    lines, issues = lines_606(service, context)
    assert issues == []
    [line] = lines
    written = dict(zip((name for name, _ in COLUMNS["606"]), line.split("|"), strict=True))
    assert (written["ncf"], written["itbis"]) == (READ, "180.00")


def test_a_consumer_number_its_qr_agrees_with_stays_off_the_606_unheld(actions):  # noqa: F811
    service, context = actions
    receipt = colmado(ncf=None, ecf=CONSUMER)
    draft, version = receipt_draft(
        service, context, receipt, "DOP", dgii_qr=qr("E320000000099")
    )
    assert "ncf_type_differs" not in dict(flags(service.dossier(context, draft)))
    version = reviewed(service, context, draft, version)

    assert approve(service, context, draft, version).outcome == "applied"
    row = registros_row(service, context, draft)
    assert (row.ready, row.missing) == (True, ())
    assert lines_606(service, context) == ([], [])
