"""Real-Postgres proof that retired product objects are gone.

Set ``ARGUS_DISPOSABLE_DATABASE_URL`` only to an isolated Supabase Postgres
database with every checked-in migration applied; never point it at shared or
production data.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

MIGRATIONS = Path(__file__).resolve().parents[1] / "supabase/migrations"
DSN = os.getenv("ARGUS_DISPOSABLE_DATABASE_URL", "").strip()

pytestmark = pytest.mark.skipif(
    not DSN,
    reason="ARGUS_DISPOSABLE_DATABASE_URL is not configured",
)

psycopg = pytest.importorskip("psycopg")

DROPPED_TABLES = (
    "backtest_jobs",
    "backtest_runs",
    "collection_strategies",
    "collections",
    "context_packets",
    "cost_ledger_entries",
    "decision_notes",
    "evidence_artifacts",
    "idea_versions",
    "ideas",
    "memory_candidates",
    "memory_consent_actions",
    "memory_prompt_history",
    "memory_provenance",
    "memory_provider_cleanup",
    "memory_provider_projections",
    "memory_reconciliations",
    "memory_records",
    "memory_settings",
    "private_alpha_access_welcome_claims",
    "private_alpha_access_welcome_deliveries",
    "public_excerpt_snapshots",
    "route_receipts",
    "run_context_packets",
    "strategies",
)

DROPPED_FUNCTIONS = (
    "argus_private.bind_guest_signup_handoff",
    "argus_private.conversation_is_personal",
    "argus_private.deletion_remove_households_and_plans",
    "argus_private.finalize_linked_guest_identity",
    "argus_private.financial_activity_is_personal",
    "argus_private.forget_invite_party",
    "argus_private.refuse_business_account_grant",
    "argus_private.reset_plan_participant_seniority",
    "argus_private.stamp_archived_claim_created_at",
    "argus_private.valid_guest_pending_action",
    "public.bind_new_guest_conversation",
    "public.default_plan_activity_owner",
    "public.is_active_household_member",
    "public.protect_guest_workspace_policy_fields",
    "public.record_goal_allocation_revision",
    "public.record_plan_definition_revision",
    "argus_private.backtest_job_result_hydrateable",
    "argus_private.claim_guest_workspace_handoff",
    "argus_private.claim_guest_workspace_handoff_by_email",
    "argus_private.enforce_registered_memory_owner",
    "argus_private.guard_guest_memory_zero_state",
    "argus_private.guard_memory_record_delete",
    "argus_private.is_registered_memory_owner",
    "argus_private.lock_memory_record_lifecycle",
    "argus_private.memory_categories_are_valid",
    "argus_private.memory_sensitivity_flags_are_valid",
    "argus_private.prepare_guest_workspace_handoff",
    "argus_private.protect_memory_child_identity",
    "argus_private.protect_memory_provider_cleanup_lifecycle",
    "argus_private.protect_memory_record_update",
    "argus_private.reject_immutable_memory_update",
    "argus_private.reserve_memory_provider_ref",
    "argus_private.validate_memory_consent_action",
    "argus_private.validate_memory_reconciliation_lifecycle",
    "argus_private.validate_memory_record_consent",
    "argus_private.validated_usage_windows",
    "public.accept_chat_turn",
    "public.admit_backtest_job",
    "public.append_conversation_message",
    "public.append_conversation_message_settling_usage",
    "public.bind_guest_conversation",
    "public.claim_expired_guest_workspaces",
    "public.claim_guest_funnel_milestone",
    "public.claim_guest_workspace_handoff",
    "public.claim_guest_workspace_handoff_by_email",
    "public.claim_private_alpha_access_welcome",
    "public.claim_research_usage",
    "public.complete_private_alpha_access_welcome",
    "public.create_feedback_settling_usage",
    "public.delete_withheld_backtest_result",
    "public.enforce_public_excerpt_source_is_live",
    "public.finalize_backtest_completion",
    "public.finalize_chat_turn",
    "public.finalize_direct_backtest_success",
    "public.mutate_conversation_activity_read_state",
    "public.prepare_guest_workspace_handoff",
    "public.prevent_evidence_artifact_immutable_update",
    "public.prevent_idea_version_immutable_update",
    "public.prevent_public_excerpt_immutable_update",
    "public.purge_expired_guest_funnel_milestones",
    "public.purge_expired_visitor_usage",
    "public.reconcile_stale_chat_turns",
    "public.reconcile_stale_conversation_activity_turns",
    "public.release_expired_private_alpha_access_welcome_claims",
    "public.release_research_usage",
    "public.replace_empty_guest_conversation",
    "public.replace_guest_conversation",
    "public.require_private_alpha_access_welcome_delivery",
    "public.revoke_public_excerpts_for_deleted_source",
    "public.settle_visitor_usage",
    "public.transition_chat_turn",
    "public.update_conversation_message_artifact",
    "public.upsert_current_decision_note",
)

DROPPED_TRIGGERS = (
    ("bind_guest_signup_handoff", "auth.users"),
    ("finalize_linked_guest_identity", "auth.users"),
    ("revoke_public_excerpts_on_conversation_purge", "public.conversations"),
    ("revoke_public_excerpts_on_conversation_soft_delete", "public.conversations"),
    ("revoke_public_excerpts_on_message_delete", "public.messages"),
    ("guard_guest_memory_zero_state", "public.guest_workspaces"),
    ("require_private_alpha_access_welcome_delivery", "public.private_alpha_allowlist"),
)

# Retained objects that the drop must leave in place.
KEPT_TABLES = (
    "argus_private.access_request_mail",
    "argus_private.access_request_notice_days",
    "argus_private.personal_invitations",
    "public.apple_sign_in_credentials",
    "public.business_fiscal_observations",
    "public.business_fiscal_operations",
    "public.financial_asset_changes",
    "public.financial_asset_details",
    "public.financial_observation_coverage",
    "public.private_alpha_allowlist",
    "public.profiles",
    "public.usage_counters",
)

KEPT_FUNCTIONS = (
    "argus_private.deletion_finish",
    "public.argus_search_symbol_casefold",
)


# Tables retired in the second drop migration.
RETIRING_TABLES = (
    "argus_private.invite_code_digests",
    "public.argus_memory_vectors",
    "public.beta_admissions",
    "public.beta_invitations",
    "public.beta_invite_quota_grants",
    "public.chat_turn_lifecycles",
    "public.checkpoint_blobs",
    "public.checkpoint_migrations",
    "public.checkpoint_writes",
    "public.checkpoints",
    "public.conversation_read_states",
    "public.conversations",
    "public.financial_budgets",
    "public.financial_debt_plans",
    "public.financial_expectations",
    "public.financial_goal_allocation_revisions",
    "public.financial_goal_allocations",
    "public.financial_goals",
    "public.financial_plan_definition_revisions",
    "public.financial_plan_links",
    "public.financial_plan_receipts",
    "public.financial_plan_responsibilities",
    "public.financial_plan_selections",
    "public.financial_shortcut_device_tokens",
    "public.financial_source_gmail_senders",
    "public.guest_funnel_milestones",
    "public.guest_workspace_handoffs",
    "public.guest_workspaces",
    "public.household_account_grants",
    "public.household_command_receipts",
    "public.household_deletion_events",
    "public.household_invitations",
    "public.household_members",
    "public.household_plan_archived_activities",
    "public.household_plan_archived_allocations",
    "public.household_plan_archived_claims",
    "public.household_plan_bindings",
    "public.household_plan_participants",
    "public.household_plan_receipts",
    "public.households",
    "public.invite_referrals",
    "public.invite_sender_refs",
    "public.messages",
    "public.visitor_usage_counters",
)


def test_erasure_guard_lists_every_retiring_table() -> None:
    migration = (MIGRATIONS / "20261231144200_erasure_without_retired_tables.sql").read_text()
    inventory = re.search(
        r"v_tables constant regclass\[\] := array\[(.*?)\];", migration, re.S
    )
    assert inventory is not None
    names = re.findall(r"'([\w.]+)'::regclass", inventory.group(1))
    assert len(names) == len(RETIRING_TABLES) == 44
    assert set(names) == set(RETIRING_TABLES)
    assert re.findall(r"if v_table = '([\w.]+)'::regclass then", migration) == [
        "public.checkpoint_migrations"
    ]


def test_drop_guard_locks_and_checks_every_retiring_table() -> None:
    migration = (MIGRATIONS / "20261231155300_drop_retired_product_tables.sql").read_text()
    lock = re.search(r"lock table\s+(.*?)\s+in access exclusive mode;", migration, re.S)
    guard = re.search(r"foreach v_table in array array\[(.*?)\] loop", migration, re.S)
    assert lock is not None and guard is not None
    locked = [name.strip() for name in lock.group(1).split(",")]
    checked = re.findall(r"'([\w.]+)'::regclass", guard.group(1))
    dropped = re.findall(r"^drop table ([\w.]+);", migration, re.M)
    assert len(locked) == len(dropped) == len(RETIRING_TABLES)
    assert set(locked) == set(dropped) == set(RETIRING_TABLES)
    assert len(checked) == len(RETIRING_TABLES) - 1
    assert set(checked) == set(RETIRING_TABLES) - {"public.checkpoint_migrations"}


@pytest.fixture(scope="module")
def cursor() -> Iterator[Any]:
    with psycopg.connect(DSN, autocommit=True) as connection:
        with connection.cursor() as cursor:
            yield cursor


def _function_count(cursor: Any, name: str) -> int:
    schema, function = name.split(".")
    cursor.execute(
        "select count(*) from pg_proc as p"
        " join pg_namespace as n on n.oid = p.pronamespace"
        " where n.nspname = %s and p.proname = %s",
        (schema, function),
    )
    return cursor.fetchone()[0]


@pytest.mark.parametrize("name", tuple(f"public.{name}" for name in DROPPED_TABLES) + RETIRING_TABLES)
def test_dropped_table_is_gone(cursor: Any, name: str) -> None:
    cursor.execute("select to_regclass(%s) is null", (name,))
    assert cursor.fetchone()[0]


@pytest.mark.parametrize("name", DROPPED_FUNCTIONS)
def test_dropped_function_is_gone(cursor: Any, name: str) -> None:
    assert _function_count(cursor, name) == 0


@pytest.mark.parametrize(("trigger", "table"), DROPPED_TRIGGERS)
def test_dropped_trigger_is_gone(cursor: Any, trigger: str, table: str) -> None:
    cursor.execute(
        "select count(*) from pg_trigger"
        " where tgname = %s and tgrelid = to_regclass(%s) and not tgisinternal",
        (trigger, table),
    )
    assert cursor.fetchone()[0] == 0


@pytest.mark.parametrize("name", KEPT_TABLES)
def test_kept_table_still_exists(cursor: Any, name: str) -> None:
    cursor.execute("select to_regclass(%s) is not null", (name,))
    assert cursor.fetchone()[0]


@pytest.mark.parametrize("name", KEPT_FUNCTIONS)
def test_kept_function_still_exists(cursor: Any, name: str) -> None:
    assert _function_count(cursor, name) == 1


def test_no_routine_body_names_a_dropped_table(cursor: Any) -> None:
    cursor.execute(
        """
        select p.oid::regprocedure::text
          from pg_proc as p
          join pg_namespace as n on n.oid = p.pronamespace
         where n.nspname in ('public', 'argus_private')
           and p.prosrc ~ ('\\mpublic\\.(' || %s || ')\\M')
        """,
        ("|".join(DROPPED_TABLES),),
    )
    assert cursor.fetchall() == []


def test_deletion_finish_does_not_name_retired_tables(cursor: Any) -> None:
    cursor.execute("select pg_get_functiondef('argus_private.deletion_finish(uuid,text)'::regprocedure)")
    definition = cursor.fetchone()[0]
    for table in RETIRING_TABLES:
        assert not re.search(r"\b" + re.escape(table.split(".")[-1]) + r"\b", definition), table
    assert "deletion_remove_households_and_plans" not in definition
    assert "forget_invite_party" not in definition


def test_no_routine_body_calls_a_dropped_function(cursor: Any) -> None:
    cursor.execute(
        """
        select p.oid::regprocedure::text
          from pg_proc as p
          join pg_namespace as n on n.oid = p.pronamespace
         where n.nspname in ('public', 'argus_private')
           and p.prosrc ~ ('\\m(' || %s || ')\\s*\\(')
        """,
        ("|".join(name.replace(".", "\\.") for name in DROPPED_FUNCTIONS),),
    )
    assert cursor.fetchall() == []


def test_every_trigger_function_and_foreign_key_target_is_live(cursor: Any) -> None:
    cursor.execute(
        """
        select t.tgname
          from pg_trigger as t
          left join pg_proc as p on p.oid = t.tgfoid
         where p.oid is null
        """
    )
    assert cursor.fetchall() == []
    cursor.execute(
        """
        select c.conname
          from pg_constraint as c
          left join pg_class as target on target.oid = c.confrelid
         where c.contype = 'f'
           and (target.oid is null or target.relkind not in ('r', 'p'))
        """
    )
    assert cursor.fetchall() == []


def test_no_live_definition_names_a_retired_relation(cursor: Any) -> None:
    # Function, row-security policy, trigger, view, and foreign-key definitions.
    cursor.execute(
        """
        select p.oid::regprocedure::text, pg_get_functiondef(p.oid)
        from pg_proc p join pg_namespace n on n.oid=p.pronamespace
        where n.nspname in ('public','argus_private') and p.prokind='f'
        union all
        select 'policy '||p.polname, coalesce(pg_get_expr(p.polqual,p.polrelid),'')
            || ' ' || coalesce(pg_get_expr(p.polwithcheck,p.polrelid),'')
        from pg_policy p join pg_class c on c.oid=p.polrelid
        join pg_namespace n on n.oid=c.relnamespace
        where n.nspname in ('public','argus_private')
        union all
        select 'trigger '||t.tgname, pg_get_triggerdef(t.oid)
        from pg_trigger t join pg_class c on c.oid=t.tgrelid
        join pg_namespace n on n.oid=c.relnamespace
        where n.nspname in ('public','argus_private','auth') and not t.tgisinternal
        union all
        select 'view '||c.relname, pg_get_viewdef(c.oid)
        from pg_class c join pg_namespace n on n.oid=c.relnamespace
        where n.nspname in ('public','argus_private') and c.relkind in ('v','m')
        union all
        select 'foreign key '||k.conname, pg_get_constraintdef(k.oid)
        from pg_constraint k join pg_class c on c.oid=k.conrelid
        join pg_namespace n on n.oid=c.relnamespace
        where n.nspname in ('public','argus_private') and k.contype='f'
        """
    )
    live = cursor.fetchall()
    names = "|".join(
        re.escape(table.split(".")[-1])
        for table in RETIRING_TABLES if table != "public.messages"
    )
    # Other schemas may have a messages table, and email usage has a messages
    # count. Only the retired public relation is forbidden.
    references = re.compile(
        r"\b(?:" + names + r")\b"
        r'|\bpublic\s*\.\s*"?messages"?\b'
        r'|\b(?:from|join|update|into|table|references)\s+"?messages"?\b(?!\s*\.)',
        re.IGNORECASE,
    )
    assert not [
        (name, match.group()) for name, body in live if (match := references.search(body))
    ]


def test_deletion_constraint_names_are_live(cursor: Any) -> None:
    cursor.execute(
        "select p.oid::regprocedure::text,p.prosrc from pg_proc p"
        " join pg_namespace n on n.oid=p.pronamespace"
        " where n.nspname in ('public','argus_private')"
    )
    body_rows = cursor.fetchall()
    keys = set()
    for _, body in body_rows:
        for names in re.findall(r"\bset\s+constraints\s+([^;]+?)\s+(?:deferred|immediate)\s*;", body, re.I):
            if names.lower().strip() != "all":
                keys |= {name.strip().replace('"', '') for name in names.split(",")}
        keys |= {
            name.replace('"', '')
            for name in re.findall(r'\bon\s+conflict\s+on\s+constraint\s+([\w."]+)', body, re.I)
        }
    cursor.execute("select constraint_name from argus_private.business_custody_deferred_keys")
    keys |= {name for (name,) in cursor.fetchall()}
    assert keys
    cursor.execute(
        "select n.nspname||'.'||c.conname, c.conname from pg_constraint c "
        "join pg_namespace n on n.oid=c.connamespace"
    )
    found = {name for pair in cursor.fetchall() for name in pair}
    assert not keys - found


def test_registered_auth_insert_and_confirmation_keep_working() -> None:
    person, guest = str(uuid4()), str(uuid4())
    with psycopg.connect(DSN) as connection, connection.transaction(force_rollback=True):
        connection.execute(
            "insert into auth.users (id,email,is_anonymous) values(%s,%s,false)",
            (person, f"auth-{person}@example.test"),
        )
        connection.execute(
            "update auth.users set email=%s,email_confirmed_at=now(),is_anonymous=false where id=%s",
            (f"confirmed-{person}@example.test", person),
        )
        assert connection.execute(
            "select email_confirmed_at is not null,is_anonymous from auth.users where id=%s",
            (person,),
        ).fetchone() == (True, False)
        connection.execute(
            "insert into public.profiles(id,email) select id,email from auth.users where id=%s",
            (person,),
        )
        connection.execute("insert into auth.users(id,is_anonymous) values(%s,true)", (guest,))
        connection.execute("insert into public.profiles(id) values(%s)", (guest,))
        connection.execute("set local role authenticated")
        connection.execute(
            "select set_config('request.jwt.claims', %s, true)",
            (json.dumps({"sub": person, "role": "authenticated", "is_anonymous": False}),),
        )
        assert connection.execute(
            "select id::text from public.profiles where id=%s", (person,)
        ).fetchone() == (person,)
        assert connection.execute(
            "update public.profiles set preferred_name='Ana' where id=%s returning id::text",
            (person,),
        ).fetchone() == (person,)
        connection.execute(
            "select set_config('request.jwt.claims', %s, true)",
            (json.dumps({"sub": guest, "role": "authenticated", "is_anonymous": True}),),
        )
        assert connection.execute(
            "select id::text from public.profiles where id=any(%s::uuid[])", ([guest,person],)
        ).fetchall() == []
        assert connection.execute(
            "update public.profiles set preferred_name='Beto' where id=%s returning id::text",
            (guest,),
        ).fetchone() is None
        connection.execute("reset role")
        assert connection.execute(
            "select preferred_name from public.profiles where id=%s", (person,)
        ).fetchone() == ("Ana",)
