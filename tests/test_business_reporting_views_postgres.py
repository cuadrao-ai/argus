from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from argus.domain.business.authority import ActionError
from argus.domain.business.reporting_views import (
    CreateView,
    UpdateView,
    delete_view,
    list_views,
    save_view,
)
from psycopg.types.json import Jsonb
from pydantic import TypeAdapter

from tests import test_business_actions_postgres as shared
from tests.test_business_report_filter_lists import STORED_BEFORE
from tests.test_business_reporting_postgres import viewer_context

users = shared.users
actions = shared.actions
pytestmark = [shared.pytestmark, pytest.mark.owner_acts]


def test_private_recipe_survives_reread_and_replay_without_result_cache(actions, users):
    service, context, _ = actions
    command = CreateView(
        name="Purchases",
        recipe={
            "filters": {"period": {"kind": "this_month"}},
            "columns": ["counterparty", "gross_amount"],
        },
    )
    key = str(uuid4())
    first = save_view(service.authority, context, command, key)
    assert save_view(service.authority, context, command, key) == first
    [saved] = list_views(service.authority, context)
    assert "period" not in saved.model_dump(mode="json")["recipe"]["filters"]
    with service.authority.pool.connection() as db:
        [stored] = db.execute(
            "select recipe from argus_private.business_saved_report_views where id=%s",
            (saved.id,),
        ).fetchone()
    assert "period" not in stored["filters"]
    assert "columns" not in saved.recipe.model_dump()
    assert saved.version == 1
    viewer = viewer_context(service, context, users["other"])
    assert list_views(service.authority, viewer) == ()
    with pytest.raises(ActionError, match="business_report_view_not_found"):
        save_view(
            service.authority,
            viewer,
            UpdateView(name="Other", recipe={}, expected_version=1),
            str(uuid4()),
            first.id,
        )
    with pytest.raises(ActionError, match="idempotency_conflict"):
        save_view(
            service.authority,
            context,
            command.model_copy(update={"name": "Changed"}),
            key,
        )


def test_concurrent_versioned_edits_cannot_overwrite_each_other(actions):
    service, context, _ = actions
    first = save_view(service.authority, context, CreateView(name="One"), str(uuid4()))

    def update(name):
        try:
            return save_view(
                service.authority,
                context,
                UpdateView(name=name, expected_version=1),
                str(uuid4()),
                first.id,
            )
        except ActionError as error:
            return error.result.code

    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(update, ["Two", "Three"]))
    assert sum(result == "business_report_view_changed" for result in results) == 1
    [latest] = list_views(service.authority, context)
    assert latest.version == 2
    key = str(uuid4())
    delete_view(service.authority, context, latest.id, 2, key)
    delete_view(service.authority, context, latest.id, 2, key)
    assert list_views(service.authority, context) == ()


def test_revoked_grant_cannot_read_or_replay_private_view(actions, users):
    service, context, _ = actions
    viewer = viewer_context(service, context, users["other"])
    key = str(uuid4())
    command = CreateView(name="Personal")
    save_view(service.authority, viewer, command, key)
    with service.authority.pool.connection() as db:
        db.execute(
            "update public.business_client_grants set revoked_at=clock_timestamp() where id=%s",
            (viewer.grant_id,),
        )
    with pytest.raises(ActionError):
        list_views(service.authority, viewer)
    with pytest.raises(ActionError):
        save_view(service.authority, viewer, command, key)


def test_client_roles_have_no_direct_view_or_receipt_access(actions):
    service, _, _ = actions
    with service.authority.pool.connection() as db:
        for role in ("anon", "authenticated"):
            for table in ("business_saved_report_views", "business_report_view_commands"):
                assert not db.execute(
                    "select has_table_privilege(%s,%s,%s)",
                    (role, "argus_private." + table, "select,insert,update,delete"),
                ).fetchone()[0]
                assert db.execute(
                    "select relrowsecurity from pg_class where oid=%s::regclass",
                    ("argus_private." + table,),
                ).fetchone()[0]


def test_a_legacy_view_naming_the_removed_stage_lists_and_opens(actions):
    from argus.domain.business.reporting_query import ReportRequest
    from argus.domain.business.reporting_store import read_report

    service, context, _ = actions
    legacy = {
        "filters": {"review_stages": ["awaiting_approval", "needs_fiscal_data"]},
        "columns": ["counterparty", "gross_amount"],
    }
    only_legacy = {"filters": {"review_stages": ["awaiting_approval"]}}
    with service.authority.pool.connection() as db:
        for name, recipe in (("Mixed", legacy), ("Open only", only_legacy)):
            db.execute(
                "insert into argus_private.business_saved_report_views (space_id,actor_id,name,recipe) values (%s,%s,%s,%s)",
                (context.actor.space_id, context.actor.actor_id, name, Jsonb(recipe)),
            )
    mixed, open_only = list_views(service.authority, context)
    assert mixed.recipe.filters.review_stages == ("needs_fiscal_data",)
    assert open_only.recipe.filters.review_stages == ()
    for view in (mixed, open_only):
        answer = read_report(
            service.authority, context, ReportRequest(filters=view.recipe.filters)
        )
        assert answer.items == ()


def test_saved_v2_layout_drops_removed_columns_and_keeps_review_stages(actions):
    from argus.domain.business.reporting_preferences import ReportRequestV2
    from argus.domain.business.reporting_store import read_report

    service, context, _ = actions
    old_order = [
        "counterparty",
        "date",
        "gross_amount",
        "currency",
        "family",
        "expense_type",
        "payment_form",
        "stage",
        "note",
        "attachment",
        "funding",
        "fiscal_number",
        "itbis_amount",
    ]
    recipe = {
        "schema_version": 2,
        "filters": {"review_stages": ["ready_for_export", "exported"]},
        "presentation": {"order": old_order, "hidden": ["family", "note"], "density": 56},
    }
    with service.authority.pool.connection() as db:
        db.execute(
            "insert into argus_private.business_saved_report_views (space_id,actor_id,name,recipe) values (%s,%s,%s,%s)",
            (
                context.actor.space_id,
                context.actor.actor_id,
                "Legacy layout",
                Jsonb(recipe),
            ),
        )
    [view] = list_views(service.authority, context)
    expected_order = [
        key for key in old_order if key not in {"currency", "family", "funding"}
    ]
    expected_order.insert(expected_order.index("gross_amount"), "net_amount")
    assert view.recipe.presentation.order == (*expected_order, "counterparty_id")
    assert view.recipe.presentation.hidden == ("note", "counterparty_id")
    assert view.recipe.presentation.density == 56
    assert view.recipe.filters.review_stages == ("ready_for_export",)
    answer = read_report(
        service.authority,
        context,
        ReportRequestV2.model_validate(view.recipe.model_dump()),
    )
    assert answer.presentation == view.recipe.presentation


def _keep(service, context, count):
    with service.authority.pool.connection() as db:
        db.execute(
            "insert into argus_private.business_saved_report_views (space_id,actor_id,name,recipe)"
            " select %s,%s,'Vista '||n,%s from generate_series(1,%s) n",
            (
                context.actor.space_id,
                context.actor.actor_id,
                Jsonb({"schema_version": 1}),
                count,
            ),
        )


def _commands(service, context):
    with service.authority.pool.connection() as db:
        return db.execute(
            "select count(*) from argus_private.business_report_view_commands"
            " where space_id=%s and actor_id=%s",
            (context.actor.space_id, context.actor.actor_id),
        ).fetchone()[0]


def test_a_person_keeps_fifty_views_in_one_business(actions, users):
    service, context, _ = actions
    _keep(service, context, 49)
    last, key = CreateView(name="Cincuenta"), str(uuid4())
    fiftieth = save_view(service.authority, context, last, key)
    one_more, later = CreateView(name="Otra"), str(uuid4())
    with pytest.raises(ActionError) as refused:
        save_view(service.authority, context, one_more, later)
    assert (refused.value.result.outcome, refused.value.result.code) == (
        "invalid_input",
        "business_report_too_large",
    )
    assert _commands(service, context) == 1
    assert len(list_views(service.authority, context)) == 50

    assert save_view(service.authority, context, last, key) == fiftieth
    renamed = save_view(
        service.authority,
        context,
        UpdateView(name="Renombrada", expected_version=1),
        str(uuid4()),
        fiftieth.id,
    )
    assert renamed.name == "Renombrada"
    viewer = viewer_context(service, context, users["other"])
    assert save_view(service.authority, viewer, one_more, str(uuid4())).name == "Otra"

    delete_view(service.authority, context, fiftieth.id, 2, str(uuid4()))
    assert save_view(service.authority, context, one_more, later).name == "Otra"


def test_two_views_saved_at_once_do_not_pass_the_limit(actions):
    service, context, _ = actions
    _keep(service, context, 49)

    def save(name):
        try:
            return save_view(
                service.authority, context, CreateView(name=name), str(uuid4())
            ).name
        except ActionError as error:
            return error.result.code

    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(save, ["Una", "Dos"]))
    assert results.count("business_report_too_large") == 1
    assert len(list_views(service.authority, context)) == 50


def test_views_stored_before_the_limit_still_list(actions):
    service, context, _ = actions
    _keep(service, context, 60)
    assert len(list_views(service.authority, context)) == 60


def test_recipes_stored_before_the_limits_list_open_change_and_delete(actions):
    from argus.domain.business.reporting_preferences import ReportInput
    from argus.domain.business.reporting_store import read_report

    service, context, _ = actions
    with service.authority.pool.connection() as db:
        for name, recipe in STORED_BEFORE.items():
            db.execute(
                "insert into argus_private.business_saved_report_views (space_id,actor_id,name,recipe) values (%s,%s,%s,%s)",
                (context.actor.space_id, context.actor.actor_id, name, Jsonb(recipe)),
            )
    views = list_views(service.authority, context)
    assert [view.name for view in views] == list(STORED_BEFORE)
    for view in views:
        recipe = view.recipe.model_dump(mode="json")
        opened = TypeAdapter(ReportInput).validate_python(recipe)
        assert read_report(service.authority, context, opened).items == ()
        change = UpdateView(name="Otra", recipe=recipe, expected_version=1)
        changed = save_view(service.authority, context, change, str(uuid4()), view.id)
        assert (changed.name, changed.recipe) == ("Otra", view.recipe)
        assert changed in list_views(service.authority, context)
        assert delete_view(service.authority, context, view.id, 2, str(uuid4())) is None
    assert list_views(service.authority, context) == ()
