"""Over the actions service on Postgres: approval needs no 606 data, a saved
declaration keeps a person's values and takes only the Tipo Id and Forma de
Pago it left unknown from the account that paid, a person adds any 606 data on
the approved record and the 606 carries it, and the export-line table is
server-only."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

import psycopg
import pytest
from argus.domain.business.contracts.actions import (
    ApproveExpense,
    ApproveIncome,
    ApproveRefund,
    CaptureNote,
    ReviewDraft,
)
from argus.domain.business.contracts.dgii import (
    FiscalReview,
    PurchaseDeclaration,
    PurchaseReview,
    SalesDeclaration,
    money_text,
)
from argus.domain.business.contracts.facts import BusinessFactPatch
from argus.domain.business.dgii_columns import PURCHASE_COLUMNS
from argus.domain.business.export import ExportPeriod
from argus.domain.business.fiscal_profile import set_profile

from tests import test_business_actions_postgres as shared
from tests import test_business_dgii_postgres as dgii
from tests import test_financial_accounts_postgres as accounts
from tests.business_accept_support import seen_gaps, shown_side
from tests.tax_id_support import business_rnc
from tests.test_business_dgii_postgres import (
    business_account,
    cash_account,
    filer_change,
)

users = shared.users
shared_actions = shared.actions
actions = dgii.actions
pytestmark = [shared.pytestmark, pytest.mark.owner_acts]
PERIOD = ExportPeriod(date(2026, 9, 1), date(2026, 9, 30))
SUPPLIER = "199990021"


def blank_declaration(**chosen) -> dict:
    return {
        **{name: None for name in PurchaseDeclaration.model_fields},
        "form": "606",
        "actual_refund": False,
        "category_suggested": False,
        **chosen,
    }


def captured(  # noqa: ANN201
    service,  # noqa: ANN001
    context,  # noqa: ANN001
    ncf,  # noqa: ANN001
    funding,  # noqa: ANN001
    declaration=None,  # noqa: ANN001
    amount="1180.00",  # noqa: ANN001
    itbis="180.00",  # noqa: ANN001
    kind="expense",  # noqa: ANN001
    occurred_on="2026-09-03",  # noqa: ANN001
):
    """One reviewed record in DOP, an expense on 2026-09-03 of 1180.00 with
    ITBIS 180.00 unless told otherwise, with a supplier RNC and the given NCF,
    and the declaration as saved."""

    capture = service.capture(
        context, CaptureNote(text=f"PRÁCTICA compra {ncf}"), str(uuid4())
    )
    facts = BusinessFactPatch.model_validate(
        {
            name: {"state": "known", "value": value}
            for name, value in {
                "kind": kind,
                "amount": amount,
                "currency": "DOP",
                "occurred_on": occurred_on,
                "counterparty": f"PRÁCTICA {ncf}",
                "funding": funding,
                "business_share": {"kind": "all"},
                "receipt_state": "fiscal_receipt",
            }.items()
        }
    )
    reviewed = service.review(
        context,
        capture.draft_id,
        ReviewDraft(
            version=capture.version,
            facts=facts,
            dgii=FiscalReview.model_validate(
                {
                    "fiscal": {"rnc": SUPPLIER, "ncf": ncf, "itbis": itbis},
                    "declaration": declaration or blank_declaration(),
                }
            ),
        ),
        str(uuid4()),
    )
    assert reviewed.outcome == "applied", reviewed
    return reviewed.draft_id, reviewed.version


def approved(service, context, draft_id, version):  # noqa: ANN001, ANN201
    outcome = service.approve(
        context,
        draft_id,
        ApproveExpense(
            version=version,
            action="record_expense",
            accept_gaps=seen_gaps(service, context, draft_id),
            suggestions=shown_side(service, context, draft_id),
        ),
        str(uuid4()),
    )
    assert outcome.outcome == "applied", outcome
    return service.dossier(context, draft_id)


def captured_income(service, context, checking, declaration=None):  # noqa: ANN001, ANN201
    """One reviewed sale: 2000.00 DOP on 2026-09-03 into the checking account,
    with the 607 declaration as saved, or with no declaration at all."""

    capture = service.capture(context, CaptureNote(text="PRÁCTICA venta"), str(uuid4()))
    facts = BusinessFactPatch.model_validate(
        {
            name: {"state": "known", "value": value}
            for name, value in {
                "kind": "income",
                "amount": "2000.00",
                "currency": "DOP",
                "occurred_on": "2026-09-03",
                "counterparty": "PRÁCTICA cliente",
                "funding": account_funding(checking),
                "business_share": {"kind": "all"},
            }.items()
        }
    )
    dgii = (
        FiscalReview.model_validate(
            {
                "fiscal": {"rnc": SUPPLIER, "ncf": "B0100000901", "itbis": "180.00"},
                "declaration": declaration,
            }
        )
        if declaration
        else None
    )
    reviewed = service.review(
        context,
        capture.draft_id,
        ReviewDraft(version=capture.version, facts=facts, dgii=dgii),
        str(uuid4()),
    )
    assert reviewed.outcome == "applied", reviewed
    return reviewed.draft_id, reviewed.version


def declared(service, context, draft_id, version, **review):  # noqa: ANN001, ANN201
    return service.review(
        context,
        draft_id,
        ReviewDraft(version=version, purchase=PurchaseReview(**review)),
        str(uuid4()),
    )


def remembered_side(service, context, funding, side: str, ncf="B0100000009") -> None:  # noqa: ANN001
    """A person typed ``side`` for the supplier on an earlier, still open
    receipt: the last choice a later receipt of that supplier follows. A typed
    purchase has no read, so this is the one source of a side it has."""

    earlier, version = captured(service, context, ncf, funding)
    typed = declared(service, context, earlier, version, **{f"{side}_amount": "1000.00"})
    assert typed.outcome == "applied", typed


def account_funding(account) -> dict:  # noqa: ANN001
    return {"kind": "business_account", "account_id": str(account)}


def rows_606(service, context):  # noqa: ANN001, ANN201
    """The handover's DGII summary and its 606 rows by column name."""

    manifest, rows = dgii.handover_dgii(service, context, PERIOD)
    names = [name for name, _ in PURCHASE_COLUMNS]
    return manifest, [dict(zip(names, row, strict=True)) for row in rows["606"]]


def row_606(service, context):  # noqa: ANN001, ANN201
    """The handover's DGII summary and its one 606 row, None when it has none."""

    manifest, rows = rows_606(service, context)
    return manifest, rows[0] if rows else None


def test_approval_fills_only_what_a_saved_declaration_left_unknown(actions):  # noqa: ANN001
    service, context, _ = actions
    cash = account_funding(cash_account(service, context))

    blank = approved(service, context, *captured(service, context, "B0100000021", cash))
    assert blank.review_state == "accepted"
    assert (blank.dgii.id_type, blank.dgii.payment_method) == ("1", "01")
    assert blank.dgii.category is None
    assert blank.history[-1].after_dgii.payment_method == "01"
    assert blank.approval_result.approved_revision < blank.history[-1].version

    chosen = approved(
        service,
        context,
        *captured(
            service,
            context,
            "B0100000022",
            cash,
            blank_declaration(payment_method="04"),
        ),
    )
    assert (chosen.dgii.id_type, chosen.dgii.payment_method) == ("1", "04")

    # Owner funds imply no payment form; the approval still goes through.
    owner = approved(
        service,
        context,
        *captured(service, context, "B0100000023", {"kind": "owner_funds"}),
    )
    assert owner.review_state == "accepted"
    assert (owner.dgii.id_type, owner.dgii.payment_method) == ("1", None)
    assert owner.dgii.category is None


def test_606_data_is_added_after_approval_and_the_606_carries_it(actions):  # noqa: ANN001
    service, context, _ = actions
    set_profile(service.authority, context, filer_change(business_rnc()), "rnc")
    cash = account_funding(cash_account(service, context))
    draft_id, version = captured(service, context, "B0100000031", cash)
    view = approved(service, context, draft_id, version)
    assert view.declaration_editable is True
    assert view.dgii.category is None
    revisions = len(view.history)

    added = declared(service, context, draft_id, view.version, category="02")
    assert added.outcome == "applied", added
    view = service.dossier(context, draft_id)
    # The Tipo de gasto picks no side: the record still lacks its amount.
    assert (view.dgii.category, view.dgii.services_amount, view.dgii.goods_amount) == ("02", None, None)
    assert "billed_amount_zero" in view.missing
    revisions += 1
    added = declared(service, context, draft_id, view.version, services_amount="1000.00")
    assert added.outcome == "applied", added
    view = service.dossier(context, draft_id)
    assert view.review_state == "accepted"
    assert (view.dgii.category, view.dgii.services_amount) == ("02", "1000.00")
    assert "billed_amount_zero" not in view.missing
    assert view.dgii.payment_method == "01"
    assert len(view.history) == revisions + 1
    assert view.history[-1].after_dgii.category == "02"
    assert view.history[-1].actor.actor_id == context.actor.actor_id
    assert view.approval_result.approved_revision < view.history[-1].version

    facts = service.review(
        context,
        draft_id,
        ReviewDraft(
            version=view.version,
            facts=BusinessFactPatch.model_validate(
                {"counterparty": {"state": "known", "value": "Otro"}}
            ),
        ),
        str(uuid4()),
    )
    assert facts.outcome == "applied", facts
    corrected = service.dossier(context, draft_id)
    assert corrected.review_state == "accepted"
    assert corrected.approval_result == view.approval_result
    assert corrected.facts.counterparty.value == "Otro"

    manifest, row = row_606(service, context)
    assert manifest["forms"]["606"]["status"] == "prepared_candidate", manifest["issues"]
    assert row["category"] == "02"
    [placed] = [
        item for item in manifest["reconciliation"] if item["draft_id"] == str(draft_id)
    ]
    assert placed["disposition"] == "606"


def legacy_amount_facts(service, context, draft_id):
    """Seed the pre-Montos JSON shape, including immutable approval evidence."""
    with service.authority.pool.connection() as db:
        db.execute("set local session_replication_role=replica")
        db.execute(
            "update public.financial_import_events set resolution=jsonb_set(resolution,'{business}',"
            " ((resolution->'business') - 'fiscal_overrides') || jsonb_build_object('facts',"
            " (resolution->'business'->'facts') - 'net_amount' - 'legal_tip')) where id=%s and owner_space_id=%s",
            (draft_id, context.actor.space_id),
        )
        db.execute(
            "update public.business_draft_revisions set after_facts=after_facts - 'net_amount' - 'legal_tip'"
            " where draft_id=%s and space_id=%s",
            (draft_id, context.actor.space_id),
        )


def test_a_record_the_old_approval_left_blank_takes_the_whole_606(actions):  # noqa: ANN001
    """The approval before this slice saved the blank form and filled nothing.
    Every 606 field a person then supplies lands on the approved record in one
    write, and the 606 carries each one."""

    service, context, _ = actions
    set_profile(service.authority, context, filer_change(business_rnc()), "rnc")
    cash = account_funding(cash_account(service, context))
    with patch(
        "argus.domain.business.actions.approval._approval_declaration",
        return_value=(None, None),
    ):
        draft_id, version = captured(service, context, "B0100000041", cash)
        view = approved(service, context, draft_id, version)
    # The Tipo Id follows the RNC; every answer a person gives is still blank.
    assert (view.dgii.category, view.dgii.payment_method) == (None, None)
    legacy_amount_facts(service, context, draft_id)

    chosen = {
        "id_type": "1",
        "category": "02",
        "payment_method": "01",
        "services_amount": "990.00",
        "itbis_proportionality": "30.00",
        "itbis_cost": "20.00",
        "selective_tax": "7.00",
        "other_taxes": "1.00",
        "legal_tip": "2.00",
    }
    added = declared(service, context, draft_id, view.version, **chosen)
    assert added.outcome == "applied", added
    view = service.dossier(context, draft_id)
    assert {name: getattr(view.dgii, name) for name in chosen} == chosen
    assert view.review_state == "accepted"

    manifest, row = row_606(service, context)
    assert manifest["forms"]["606"]["status"] == "prepared_candidate", manifest["issues"]
    assert {name: row[name] for name in chosen} == chosen


def test_a_restaurant_receipt_ships_its_base_itbis_and_tip(actions):  # noqa: ANN001
    """1000.00 base, 180.00 ITBIS, 100.00 propina legal: 1280.00 on the receipt.
    Approved with no 606 data. The tip comes after, with the expense type, and
    the base is the total less ITBIS and tip."""

    service, context, _ = actions
    set_profile(service.authority, context, filer_change(business_rnc()), "rnc")
    cash = account_funding(cash_account(service, context))
    draft_id, version = captured(service, context, "B0100000042", cash, amount="1280.00")
    view = approved(service, context, draft_id, version)
    legacy_amount_facts(service, context, draft_id)
    added = declared(
        service,
        context,
        draft_id,
        view.version,
        category="02",
        payment_method="01",
        legal_tip="100.00",
        services_amount="1000.00",
    )
    assert added.outcome == "applied", added
    view = service.dossier(context, draft_id)
    assert (view.dgii.services_amount, view.dgii.legal_tip) == ("1000.00", "100.00")

    manifest, row = row_606(service, context)
    assert manifest["forms"]["606"]["status"] == "prepared_candidate", manifest["issues"]
    assert (
        row["services_amount"],
        row["billed_amount"],
        row["itbis"],
        row["legal_tip"],
    ) == ("1000.00", "1000.00", "180.00", "100.00")


def test_a_debit_note_names_the_comprobante_it_modifies_after_approval(actions):  # noqa: ANN001
    """A B03 debit note is approved like any purchase. The comprobante it
    modifies is 606 data, written after approval, and the 606 carries it."""

    service, context, _ = actions
    set_profile(service.authority, context, filer_change(business_rnc()), "rnc")
    cash = account_funding(cash_account(service, context))
    draft_id, version = captured(service, context, "B0300000011", cash)
    view = approved(service, context, draft_id, version)
    assert view.dgii.modified_ncf is None
    added = declared(
        service,
        context,
        draft_id,
        view.version,
        category="02",
        payment_method="01",
        modified_ncf="B0100000001",
        services_amount="1000.00",
    )
    assert added.outcome == "applied", added
    assert service.dossier(context, draft_id).dgii.modified_ncf == "B0100000001"

    manifest, row = row_606(service, context)
    assert manifest["forms"]["606"]["status"] == "prepared_candidate", manifest["issues"]
    assert (row["ncf"], row["modified_ncf"]) == ("B0300000011", "B0100000001")


def test_an_approved_credit_note_keeps_the_refund_its_approval_recorded(actions):  # noqa: ANN001
    """The approval checks a refund against its purchase and the money keeps
    the link, so an approved record keeps it too: an open note moves freely,
    an approved one cannot move to a purchase the approval would refuse, and
    neither the link nor the refund flag changes. The comprobante it modifies
    stays 606 data, and the export holds a number that disagrees with the
    linked purchase."""

    service, context, _ = actions
    set_profile(service.authority, context, filer_change(business_rnc()), "rnc")
    cash = account_funding(cash_account(service, context))

    def purchase(ncf, funding, **money):  # noqa: ANN001, ANN202
        draft_id, version = captured(service, context, ncf, funding, **money)
        view = approved(service, context, draft_id, version)
        reviewed = declared(
            service, context, draft_id, view.version, category="09", payment_method="03",
            goods_amount=money_text(Decimal(view.net_amount.amount)),
        )
        assert reviewed.outcome == "applied", reviewed
        return draft_id, str(view.approval_result.activity_id)

    def credit_note(ncf, modified_ncf, activity_id):  # noqa: ANN001, ANN202
        return captured(
            service,
            context,
            ncf,
            cash,
            blank_declaration(
                id_type="1",
                category="09",
                goods_amount="100.00",
                services_amount="0.00",
                paid_on="2026-09-10",
                payment_method="06",
                modified_ncf=modified_ncf,
                actual_refund=True,
                purchase_activity_id=activity_id,
            ),
            amount="118.00",
            itbis="18.00",
            kind="refund",
            occurred_on="2026-09-10",
        )

    def approve_refund(draft_id, version):  # noqa: ANN001, ANN202
        return service.approve_refund(
            context,
            draft_id,
            ApproveRefund(
                version=version,
                action="record_refund",
                accept_gaps=seen_gaps(service, context, draft_id),
            ),
            str(uuid4()),
        )

    def answer(outcome):  # noqa: ANN001, ANN202
        return outcome.outcome, getattr(outcome, "code", None)

    unsupported = ("invalid_input", "recorded_correction_unsupported")
    first_draft, first = purchase("B0100002301", cash)
    _, small = purchase("B0100002302", cash, amount="59.00", itbis="9.00")
    _, owner = purchase("B0100002303", {"kind": "owner_funds"})

    refused = approve_refund(*credit_note("B0400000011", "B0100002302", small))
    assert answer(refused) == ("invalid_input", "refund_limit")
    refused = approve_refund(*credit_note("B0400000012", "B0100002303", owner))
    assert answer(refused) == unsupported

    credit, version = credit_note("B0400000013", "B0100002302", small)
    relinked = declared(
        service,
        context,
        credit,
        version,
        modified_ncf="B0100002301",
        purchase_activity_id=first,
    )
    assert relinked.outcome == "applied", relinked
    recorded = approve_refund(credit, relinked.version)
    assert recorded.outcome == "applied", recorded

    view = service.dossier(context, credit)
    assert view.declaration_editable is True
    for moved in (
        {"modified_ncf": "B0100002302", "purchase_activity_id": small},
        {"modified_ncf": "B0100002303", "purchase_activity_id": owner},
        {"purchase_activity_id": None},
        {"actual_refund": False},
    ):
        refused = declared(service, context, credit, view.version, **moved)
        assert answer(refused) == unsupported, moved
    after = service.dossier(context, credit)
    assert (after.version, after.dgii, len(after.history)) == (
        view.version,
        view.dgii,
        len(view.history),
    )

    plain = service.dossier(context, first_draft)
    refused = declared(service, context, first_draft, plain.version, actual_refund=True)
    assert answer(refused) == unsupported
    unchanged = declared(
        service, context, first_draft, plain.version, actual_refund=False
    )
    assert unchanged.outcome == "applied", unchanged

    same = declared(
        service,
        context,
        credit,
        view.version,
        actual_refund=True,
        purchase_activity_id=first,
    )
    assert same.outcome == "applied", same
    wrong_number = declared(
        service, context, credit, same.version, modified_ncf="B0100002302"
    )
    assert wrong_number.outcome == "applied", wrong_number
    manifest, _ = rows_606(service, context)
    assert manifest["forms"]["606"]["status"] == "needs_review"
    assert "fiscal_credit_reference_conflict" in {
        issue["code"] for issue in manifest["issues"]
    }

    corrected = declared(
        service, context, credit, wrong_number.version, modified_ncf="b01-00002301"
    )
    assert corrected.outcome == "applied", corrected
    manifest, rows = rows_606(service, context)
    assert manifest["forms"]["606"]["status"] == "prepared_candidate", manifest["issues"]
    note = next(row for row in rows if row["ncf"] == "B0400000013")
    assert note["modified_ncf"] == "B0100002301"
    assert str(service.dossier(context, credit).dgii.purchase_activity_id) == first


def test_a_wrong_refund_flag_on_an_approved_expense_can_be_cleared(actions):  # noqa: ANN001
    """The money holds no refund for an expense, so a flag saved by mistake and
    its link can be cleared; setting either refund claim stays refused."""

    service, context, _ = actions
    set_profile(service.authority, context, filer_change(business_rnc()), "rnc")
    draft_id, version = captured(
        service,
        context,
        "B0100002401",
        {"kind": "owner_funds"},
        blank_declaration(
            id_type="1",
            category="09",
            goods_amount="1000.00",
            services_amount="0.00",
            payment_method="01",
            actual_refund=True,
        ),
    )
    view = approved(service, context, draft_id, version)
    manifest, line = row_606(service, context)
    assert manifest["forms"]["606"]["status"] == "needs_review"
    assert line is None

    assert "actual_refund" in view.editable_fields
    cleared = declared(service, context, draft_id, view.version, actual_refund=False)
    assert cleared.outcome == "applied", cleared
    view = service.dossier(context, draft_id)
    assert "actual_refund" not in view.editable_fields
    refused = declared(service, context, draft_id, view.version, actual_refund=True)
    assert (refused.outcome, refused.code) == (
        "invalid_input",
        "recorded_correction_unsupported",
    )
    assert service.dossier(context, draft_id).dgii.actual_refund is False
    manifest, line = row_606(service, context)
    assert manifest["forms"]["606"]["status"] == "prepared_candidate"
    assert line["ncf"] == "B0100002401"


def test_a_credit_number_approved_as_an_expense_refuses_a_refund_claim(actions):  # noqa: ANN001
    """A rule on the kind alone would let a B04 approved as an expense claim a
    refund the money does not hold."""

    service, context, _ = actions
    set_profile(service.authority, context, filer_change(business_rnc()), "rnc")
    draft_id, version = captured(service, context, "B0400000021", {"kind": "owner_funds"})
    view = approved(service, context, draft_id, version)
    refused = declared(service, context, draft_id, view.version, actual_refund=True)
    assert (refused.outcome, refused.code) == (
        "invalid_input",
        "recorded_correction_unsupported",
    )


def test_registros_loads_a_row_whose_payment_year_was_mistyped(actions):  # noqa: ANN001
    from argus.domain.business.reporting_query import ReportRequest
    from argus.domain.business.reporting_store import read_report
    from argus.domain.business.spaces import PostgresSpaceStore

    service, context, _ = actions
    PostgresSpaceStore(service.authority.pool).rename(
        context.owner_id, dgii.PRACTICE_NAME
    )
    set_profile(service.authority, context, filer_change(business_rnc()), "rnc")
    cash = account_funding(cash_account(service, context))
    draft_id, version = captured(service, context, "B0100000041", cash)
    view = approved(service, context, draft_id, version)
    outcome = declared(
        service, context, draft_id, view.version,
        category="02", paid_on="2026-09-05", services_amount="1000.00",
    )
    assert outcome.outcome == "applied", outcome

    # The report's declaration owner is the latest fiscal revision, not the
    # mutable draft. Seed its historical bad date and restore immutability
    # within the same transaction before reading it.
    with service.authority.pool.connection() as db, db.transaction():
        db.execute("alter table public.business_draft_revisions disable trigger business_revision_immutable")
        seeded = db.execute(
            "update public.business_draft_revisions set after_dgii=jsonb_set("
            "after_dgii,'{paid_on}',to_jsonb(%s::text)) where draft_id=%s and version=%s",
            ("0026-09-05", draft_id, outcome.version),
        )
        assert seeded.rowcount == 1
        db.execute("alter table public.business_draft_revisions enable trigger business_revision_immutable")

    answer = read_report(service.authority, context, ReportRequest())

    assert [(row.draft_id, row.stage, row.export_missing) for row in answer.items] == [
        (str(draft_id), "needs_fiscal_data", "payment_before_invoice")
    ]


#: An amount a receipt can hold and no 606 cell can: 30 whole digits.
BEYOND = "123456789012345678901234567890"


def test_a_receipt_with_a_total_beyond_the_606_limit_opens_to_be_corrected(actions):  # noqa: ANN001
    service, context, _ = actions
    cash = account_funding(cash_account(service, context))
    draft_id, version = captured(
        service, context, "B0100000042", cash, amount=BEYOND, itbis="1"
    )

    view = service.dossier(context, draft_id)
    refused = service.approve(
        context,
        draft_id,
        ApproveExpense(
            version=version,
            action="record_expense",
            accept_gaps=seen_gaps(service, context, draft_id),
        ),
        str(uuid4()),
    )

    assert view.facts.amount.value == BEYOND
    assert (refused.outcome, refused.code) == ("invalid_input", "amount_out_of_range")
    corrected = service.review(
        context,
        draft_id,
        ReviewDraft(
            version=view.version,
            facts=BusinessFactPatch.model_validate(
                {"amount": {"state": "known", "value": "1180.00"}}
            ),
        ),
        str(uuid4()),
    )
    assert corrected.outcome == "applied", corrected
    recorded = approved(service, context, draft_id, corrected.version)
    assert recorded.review_state == "accepted"


def read_itbis(service, context, draft_id, itbis):  # noqa: ANN001
    """Seed the ITBIS as a read stores it: any amount of up to 40 characters,
    where a person types at most the 606's own limit."""

    with service.authority.pool.connection() as db:
        db.execute("set local session_replication_role=replica")
        db.execute(
            "update public.financial_import_events set resolution=jsonb_set(resolution,"
            "'{business,facts,fiscal,itbis,value}',to_jsonb(%s::text))"
            " where id=%s and owner_space_id=%s",
            (itbis, draft_id, context.actor.space_id),
        )
        db.execute(
            "update public.business_draft_revisions set after_facts=jsonb_set(after_facts,"
            "'{fiscal,itbis,value}',to_jsonb(%s::text)) where draft_id=%s and space_id=%s",
            (itbis, draft_id, context.actor.space_id),
        )


def test_a_read_itbis_beyond_the_606_limit_is_held_in_registros_and_the_606(actions):  # noqa: ANN001
    from argus.domain.business.reporting_query import ReportRequest
    from argus.domain.business.reporting_store import read_report
    from argus.domain.business.spaces import PostgresSpaceStore

    service, context, _ = actions
    PostgresSpaceStore(service.authority.pool).rename(
        context.owner_id, dgii.PRACTICE_NAME
    )
    set_profile(service.authority, context, filer_change(business_rnc()), "rnc")
    cash = account_funding(cash_account(service, context))
    draft_id, version = captured(
        service, context, "B0100000043", cash, blank_declaration(category="02")
    )
    read_itbis(service, context, draft_id, BEYOND)

    opened = service.dossier(context, draft_id)
    approved(service, context, draft_id, version)
    answer = read_report(service.authority, context, ReportRequest())
    _, lines = rows_606(service, context)

    assert opened.facts.fiscal.itbis.value == BEYOND
    assert [flag.code for flag in opened.review_flags] == ["itbis_high"]
    assert [(row.draft_id, row.stage, row.export_missing) for row in answer.items] == [
        (str(draft_id), "needs_fiscal_data", "detail_missing")
    ]
    assert lines == []


def test_a_record_that_takes_no_606_refuses_the_606_write(actions):  # noqa: ANN001
    """An income carries a 607 or nothing. It reads declaration_editable false,
    open or approved, and a 606 write on it is refused with a clear code
    instead of answering applied and saving nothing."""

    service, context, _ = actions
    checking = business_account(service, context, "checking", "PRÁCTICA banco")
    draft_id, version = captured_income(service, context, checking)
    assert service.dossier(context, draft_id).declaration_editable is False
    refused = declared(service, context, draft_id, version, category="02")
    assert refused.code == "fiscal_direction_unsupported", refused
    view = service.dossier(context, draft_id)
    assert view.version == version
    assert view.dgii.form == "607"
    assert view.dgii.billed_amount == "2000.00"

    recorded = service.approve_income(
        context,
        draft_id,
        ApproveIncome(
            version=version,
            action="record_income",
            accept_gaps=seen_gaps(service, context, draft_id),
        ),
        str(uuid4()),
    )
    assert recorded.outcome == "applied", recorded
    view = service.dossier(context, draft_id)
    assert (view.review_state, view.declaration_editable) == ("accepted", False)
    refused = declared(
        service, context, draft_id, view.version, category="02", payment_method="01"
    )
    assert refused.code == "fiscal_direction_unsupported", refused
    after = service.dossier(context, draft_id)
    assert (after.version, after.dgii, len(after.history)) == (
        view.version,
        view.dgii,
        len(view.history),
    )

    # A sale with its 607 saved: that declaration is not a 606 either.
    sale = {**{name: None for name in SalesDeclaration.model_fields}, "form": "607"}
    draft_id, version = captured_income(service, context, checking, declaration=sale)
    assert service.dossier(context, draft_id).declaration_editable is False
    refused = declared(service, context, draft_id, version, category="02")
    assert refused.code == "fiscal_direction_unsupported", refused
    assert service.dossier(context, draft_id).dgii.form == "607"


def test_export_lines_are_server_only_and_append_only(actions):  # noqa: ANN001
    """A signed-in person cannot read the table. The service role reads and
    inserts and can neither update nor delete: a recorded line stays."""

    service, context, _ = actions
    with psycopg.connect(accounts.DSN) as connection, connection.cursor() as cursor:
        cursor.execute(
            "select has_table_privilege('service_role',"
            " 'public.business_dgii_export_lines', 'SELECT'),"
            " has_table_privilege('service_role',"
            " 'public.business_dgii_export_lines', 'INSERT'),"
            " has_table_privilege('service_role',"
            " 'public.business_dgii_export_lines', 'UPDATE'),"
            " has_table_privilege('service_role',"
            " 'public.business_dgii_export_lines', 'DELETE')"
        )
        assert cursor.fetchone() == (True, True, False, False)
        for statement in (
            "update public.business_dgii_export_lines set form = form",
            "delete from public.business_dgii_export_lines",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with connection.transaction():
                    cursor.execute("set local role service_role")
                    cursor.execute(statement)
        cursor.execute("set local role authenticated")
        cursor.execute(
            "select set_config('request.jwt.claims', %s, true)",
            (
                json.dumps(
                    {
                        "sub": str(context.actor.actor_id),
                        "role": "authenticated",
                        "is_anonymous": False,
                    }
                ),
            ),
        )
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cursor.execute("select 1 from public.business_dgii_export_lines limit 1")
