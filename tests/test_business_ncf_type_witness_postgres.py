"""On real Postgres: the number agrees with its document (#2865). A person's
edit to another comprobante type than the receipt's QR or its read raises
``ncf_type_differs`` on the next read; the Bandeja needs attention and the
accept names the gap. Against the QR the 606 holds the accepted record;
against the read nothing holds it. Other digits of the same type are a fix."""

from __future__ import annotations

from urllib.parse import urlencode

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


def qr(encf: str):
    query = urlencode(
        {"RncEmisor": SUPPLIER, "ENCF": encf, "MontoTotal": "1180.00", "CodigoSeguridad": "AbC123"}
    )
    return parse_dgii_url(f"https://fc.dgii.gov.do/eCF/ConsultaTimbreFC?{query}")


def read_e_cf(service, context, *, with_qr: bool):
    receipt = colmado(ncf=None, ecf=READ)
    return receipt_draft(service, context, receipt, "DOP", dgii_qr=qr(READ) if with_qr else None)


def edit_number(service, context, draft, version, number):
    """A person keys the number in place of the read one."""

    return reviewed(
        service,
        context,
        draft,
        version,
        dgii={
            "fiscal": {"rnc": SUPPLIER, "ncf": number, "itbis": "180.00"},
            "declaration": saved_declaration(
                category="09", services_amount="0.00", goods_amount="1000.00"
            ),
        },
    )


def flags(view):
    return [(flag.code, flag.confirm) for flag in view.review_flags]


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
    assert "invalid_ncf" in service.dossier(context, draft).missing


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
