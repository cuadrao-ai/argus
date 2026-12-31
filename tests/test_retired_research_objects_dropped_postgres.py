"""Real-Postgres proof that the retired research, backtest and memory objects are gone.

Set ``ARGUS_DISPOSABLE_DATABASE_URL`` only to an isolated Supabase Postgres
database with every checked-in migration applied; never point it at shared or
production data.
"""

from __future__ import annotations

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
    ("revoke_public_excerpts_on_conversation_purge", "public.conversations"),
    ("revoke_public_excerpts_on_conversation_soft_delete", "public.conversations"),
    ("revoke_public_excerpts_on_message_delete", "public.messages"),
    ("guard_guest_memory_zero_state", "public.guest_workspaces"),
    ("require_private_alpha_access_welcome_delivery", "public.private_alpha_allowlist"),
)

# Account deletion, Business custody or a live trigger still reads these.
KEPT_TABLES = (
    "argus_memory_vectors",
    "chat_turn_lifecycles",
    "checkpoint_blobs",
    "checkpoint_migrations",
    "checkpoint_writes",
    "checkpoints",
    "conversation_read_states",
    "conversations",
    "guest_funnel_milestones",
    "guest_workspace_handoffs",
    "guest_workspaces",
    "messages",
    "visitor_usage_counters",
    "private_alpha_allowlist",
    "profiles",
    "usage_counters",
)

KEPT_FUNCTIONS = (
    "argus_private.bind_guest_signup_handoff",
    "argus_private.conversation_is_personal",
    "argus_private.deletion_finish",
    "argus_private.finalize_linked_guest_identity",
    "argus_private.valid_guest_pending_action",
    "public.argus_search_symbol_casefold",
    "public.bind_new_guest_conversation",
    "public.protect_guest_workspace_policy_fields",
)


# Retired stores stay present until the separate drop migration ships.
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


@pytest.mark.parametrize("name", DROPPED_TABLES)
def test_dropped_table_is_gone(cursor: Any, name: str) -> None:
    cursor.execute("select to_regclass(%s) is null", (f"public.{name}",))
    assert cursor.fetchone()[0]


@pytest.mark.parametrize("name", DROPPED_FUNCTIONS)
def test_dropped_function_is_gone(cursor: Any, name: str) -> None:
    assert _function_count(cursor, name) == 0


@pytest.mark.parametrize(("trigger", "table"), DROPPED_TRIGGERS)
def test_dropped_trigger_is_gone(cursor: Any, trigger: str, table: str) -> None:
    cursor.execute(
        "select count(*) from pg_trigger"
        " where tgname = %s and tgrelid = %s::regclass and not tgisinternal",
        (trigger, table),
    )
    assert cursor.fetchone()[0] == 0


@pytest.mark.parametrize("name", KEPT_TABLES)
def test_kept_table_still_exists(cursor: Any, name: str) -> None:
    cursor.execute("select to_regclass(%s) is not null", (f"public.{name}",))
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


def test_kept_chat_and_guest_rows_still_write_and_delete() -> None:
    """The dropped triggers fired on these writes, so prove the writes survive them."""
    person, conversation = str(uuid4()), str(uuid4())
    with psycopg.connect(DSN) as connection:
        try:
            connection.execute(
                "insert into auth.users (id, email, is_anonymous) values (%s, null, true)",
                (person,),
            )
            connection.execute(
                "insert into public.profiles (id, email) values (%s, null)", (person,)
            )
            connection.execute(
                "insert into public.conversations (id, user_id, title)"
                " values (%s, %s, 'kept chat row')",
                (conversation, person),
            )
            message = connection.execute(
                "insert into public.messages (conversation_id, user_id, role, content)"
                " values (%s, %s, 'user', 'kept message') returning id",
                (conversation, person),
            ).fetchone()[0]
            connection.execute(
                "insert into public.guest_workspaces"
                " (user_id, conversation_id, created_at, expires_at)"
                " values (%s, %s, now(), now() + interval '7 days')",
                (person, conversation),
            )
            connection.execute(
                "update public.guest_workspaces set status = 'expired'"
                " where user_id = %s",
                (person,),
            )
            connection.execute(
                "update public.conversations set deleted_at = now() where id = %s",
                (conversation,),
            )
            connection.execute("delete from public.messages where id = %s", (message,))
            connection.execute(
                "delete from public.conversations where id = %s", (conversation,)
            )
            assert connection.execute(
                "select count(*) from public.conversations where id = %s",
                (conversation,),
            ).fetchone() == (0,)
        finally:
            connection.rollback()


def test_retired_tables_have_no_incoming_foreign_key_from_a_retained_table(cursor: Any) -> None:
    cursor.execute(
        "select conrelid::regclass::text, conname, confrelid::regclass::text"
        " from pg_constraint where contype='f' and confrelid=any(%s::regclass[])"
        " and not conrelid=any(%s::regclass[])",
        (list(RETIRING_TABLES), list(RETIRING_TABLES)),
    )
    assert cursor.fetchall() == []


def test_deletion_finish_does_not_name_retired_tables(cursor: Any) -> None:
    cursor.execute("select pg_get_functiondef('argus_private.deletion_finish(uuid,text)'::regprocedure)")
    definition = cursor.fetchone()[0]
    for table in RETIRING_TABLES:
        assert not re.search(r"\b" + re.escape(table.split(".")[-1]) + r"\b", definition), table
    assert "deletion_remove_households_and_plans" not in definition
    assert "forget_invite_party" not in definition


def _erasure_migration() -> str:
    return (MIGRATIONS / "20261231144200_erasure_without_retired_tables.sql").read_text()


def test_erasure_guard_lists_every_retiring_table() -> None:
    migration = _erasure_migration()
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


def _previous_deletion_finish() -> str:
    text = (MIGRATIONS / "20261224111500_personal_invitations.sql").read_text()
    prefix = "create or replace function argus_private.deletion_finish("
    start = text.index(prefix)
    return text[start:text.index("\n$$;", start) + len("\n$$;")]


def _deletion_finish_definition(db: Any) -> str:
    return db.execute(
        "select pg_get_functiondef('argus_private.deletion_finish(uuid,text)'::regprocedure)"
    ).fetchone()[0]


def _erasure_migration_body() -> str:
    migration = _erasure_migration()
    assert migration.startswith("begin;\n") and migration.rstrip().endswith("commit;")
    return migration.removeprefix("begin;\n").rstrip().removesuffix("commit;")


def test_erasure_migration_refuses_legacy_plan_history_and_keeps_erasure() -> None:
    """A rejected migration must leave the previous deletion function usable."""
    from datetime import date

    from tests.account_deletion_retained_rows import seed_plan, seed_retained_group

    body = _erasure_migration_body()
    person = str(uuid4())
    with psycopg.connect(DSN) as db, db.transaction(force_rollback=True):
        db.execute(_previous_deletion_finish())
        previous = _deletion_finish_definition(db)
        db.execute(
            "insert into auth.users(id,email,is_anonymous) values(%s,%s,false)",
            (person, f"migration-guard-{person}@example.test"),
        )
        group, member = seed_retained_group(db, person)
        seed_plan(
            db, None, group, person, member, "bill",
            {
                "kind": "bill", "title": "Synthetic plan", "currency": "DOP",
                "amount": "100", "account_id": None,
                "schedule": {"cadence": "once", "start_date": date.today().isoformat()},
            },
        )
        assert db.execute(
            "select count(*) from public.financial_plan_definition_revisions where owner_id=%s",
            (person,),
        ).fetchone()[0] > 0
        with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState) as raised:
            with db.transaction():
                db.execute(body)
        message = raised.value.diag.message_primary
        assert "retired tables are not empty" in message
        assert "financial_plan_definition_revisions" in message
        assert "financial_expectations" in message
        assert "household_plan_bindings" in message
        assert _deletion_finish_definition(db) == previous
        assert db.execute(
            "select exists(select 1 from public.financial_plan_definition_revisions where owner_id=%s)",
            (person,),
        ).fetchone() == (True,)

        db.execute("select set_config('argus.locked_history_writer', 'deletion', true)")
        db.execute("select argus_private.deletion_finish(%s, null)", (person,))
        db.execute("delete from auth.users where id=%s", (person,))
        assert db.execute(
            "select 1 from auth.users where id=%s", (person,)
        ).fetchone() is None
        assert db.execute(
            "select 1 from public.financial_plan_definition_revisions where owner_id=%s",
            (person,),
        ).fetchone() is None



def test_erasure_migration_accepts_empty_retired_tables_with_checkpoint_versions() -> None:
    from psycopg import sql

    relations = [sql.Identifier(*table.split(".")) for table in RETIRING_TABLES]
    def row_counts(db: Any) -> tuple[int, ...]:
        return tuple(
            db.execute(sql.SQL("select count(*) from {}").format(table)).fetchone()[0]
            for table in relations
        )

    with psycopg.connect(DSN, autocommit=True) as db:
        before = row_counts(db)
        current = _deletion_finish_definition(db)
        with db.transaction(force_rollback=True):
            # Other synthetic fixtures can leave old invite history. Build the
            # empty case privately inside this rolled-back transaction; no kept
            # table or prior fixture row is removed outside it.
            db.execute(sql.SQL("truncate table {}").format(sql.SQL(", ").join(
                table for name, table in zip(RETIRING_TABLES, relations, strict=True)
                if name != "public.checkpoint_migrations"
            )))
            db.execute(_previous_deletion_finish())
            previous = _deletion_finish_definition(db)
            db.execute(
                "insert into public.checkpoint_migrations(v) values (1) on conflict do nothing"
            )
            checkpoint_count = db.execute(
                "select count(*) from public.checkpoint_migrations"
            ).fetchone()[0]
            db.execute(_erasure_migration_body())
            assert _deletion_finish_definition(db) != previous
            assert "deletion_remove_households_and_plans" not in _deletion_finish_definition(db)
            assert db.execute(
                "select count(*) from public.checkpoint_migrations"
            ).fetchone() == (checkpoint_count,)
        assert row_counts(db) == before
        assert _deletion_finish_definition(db) == current
