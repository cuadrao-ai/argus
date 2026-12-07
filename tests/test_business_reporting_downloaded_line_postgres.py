"""A line left in `business_dgii_export_lines` by the retired DGII TXT changes
nothing a Registros row or card shows."""

import pytest
from argus.domain.business.fiscal_profile import set_profile
from argus.domain.business.reporting_query import ReportRequest
from argus.domain.business.reporting_store import read_report
from argus.domain.business.spaces import PostgresSpaceStore

from tests import test_business_actions_postgres as shared
from tests.tax_id_support import business_rnc
from tests.test_business_declaration_after_approval_postgres import (
    account_funding,
    approved,
    captured,
    declared,
)
from tests.test_business_dgii_postgres import PRACTICE_NAME, cash_account, filer_change

users = shared.users
actions = shared.actions
pytestmark = [shared.pytestmark, pytest.mark.owner_acts]


def test_a_downloaded_line_reads_as_the_same_row_never_downloaded(actions):
    service, context, _ = actions
    PostgresSpaceStore(service.authority.pool).rename(context.owner_id, PRACTICE_NAME)
    set_profile(service.authority, context, filer_change(business_rnc()), "rnc")
    complete, version = captured(
        service, context, "B0100000031", account_funding(cash_account(service, context))
    )
    view = approved(service, context, complete, version)
    assert declared(
        service, context, complete, view.version, category="02", services_amount="1000.00"
    ).outcome == "applied"
    shared.ready(service, context)

    def shown():
        answer = read_report(service.authority, context, ReportRequest())
        [row] = answer.items
        return row, answer.overview

    def download():
        with service.authority.pool.connection() as db:
            db.execute(
                "insert into public.business_dgii_export_lines"
                "(space_id,activity_id,form,period,actor_id)"
                " values(%s,%s,'606','202609',%s)",
                (
                    context.actor.space_id,
                    view.approval_result.activity_id,
                    context.actor.actor_id,
                ),
            )

    def forget_download():
        with service.authority.pool.connection() as db:
            db.execute(
                "delete from public.business_dgii_export_lines where space_id=%s",
                (context.actor.space_id,),
            )

    never_downloaded = shown()
    assert (never_downloaded[0].stage, never_downloaded[0].export_line) == (
        "ready_for_export",
        True,
    )
    download()
    assert shown() == never_downloaded

    current = service.dossier(context, complete)
    changed = declared(service, context, complete, current.version, category=None)
    assert changed.outcome == "applied"
    edited_after_download = shown()
    assert (
        edited_after_download[0].stage,
        edited_after_download[0].fiscal_data,
        edited_after_download[0].export_line,
    ) == ("needs_fiscal_data", "missing", False)
    forget_download()
    assert shown() == edited_after_download

