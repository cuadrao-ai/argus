from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

import scripts.ops.production_migration_gate as migration_gate
from scripts.ops.production_migration_gate import (
    AppliedMigration,
    CandidateMigration,
    MigrationGateError,
    ProductionDatabaseTarget,
    build_migration_report,
    classify_migration,
    load_gate_contract,
    read_applied_migrations,
    read_candidate_migrations,
)


def test_missing_additive_migration_blocks_promotion() -> None:
    candidate = CandidateMigration.from_source(
        "supabase/migrations/20260812000000_add_release_marker.sql",
        "create table public.release_marker (id uuid primary key);",
    )

    report = build_migration_report(
        candidate_sha="a" * 40,
        target=ProductionDatabaseTarget(
            project_ref="production-ref",
            database_host="pooler.supabase.test",
        ),
        candidate_migrations=[candidate],
        applied_migrations=[],
    )

    assert report["status"] == "blocked"
    assert report["stop_reasons"] == ["missing_candidate_migrations"]
    assert report["latest_applied_version"] is None
    assert report["human_approval"] == "required_before_out_of_band_apply"
    assert report["apply_result"] == "not_performed_by_gate"
    assert report["readback"] == "blocked_pending_schema_parity"
    assert report["missing_migrations"] == [
        {
            "version": "20260812000000",
            "name": "add_release_marker",
            "path": ("supabase/migrations/" "20260812000000_add_release_marker.sql"),
            "sha256": candidate.sha256,
            "statement_count": 1,
            "statements_sha256": candidate.statements_sha256,
            "classification": "additive",
            "classification_basis": "conservative_top_level_sql",
            "live_requirement": "human_review_and_live_readback",
        }
    ]


def test_exact_version_and_name_parity_passes() -> None:
    candidate = CandidateMigration.from_source(
        "supabase/migrations/20260812000000_add_release_marker.sql",
        "create table public.release_marker (id uuid primary key);",
    )

    report = build_migration_report(
        candidate_sha="b" * 40,
        target=ProductionDatabaseTarget(
            project_ref="production-ref",
            database_host="pooler.supabase.test",
        ),
        candidate_migrations=[candidate],
        applied_migrations=[
            AppliedMigration(
                version="20260812000000",
                name="add_release_marker",
                statements=(candidate.source,),
            )
        ],
    )

    assert report["status"] == "pass"
    assert report["stop_reasons"] == []
    assert report["latest_applied_version"] == "20260812000000"
    assert report["human_approval"] == "not_required_no_gap"
    assert report["apply_result"] == "not_performed_by_gate"
    assert report["readback"] == "migration_ledger_parity_verified"
    assert report["missing_migrations"] == []
    assert report["applied_migrations"] == [
        {
            "version": "20260812000000",
            "name": "add_release_marker",
            "statement_count": 1,
            "statements_sha256": AppliedMigration(
                version=candidate.version,
                name=candidate.name,
                statements=(candidate.source,),
            )
            .snapshot()
            .statements_sha256,
        }
    ]


def test_post_reconciliation_applied_only_and_name_drift_both_block() -> None:
    candidate = CandidateMigration.from_source(
        "supabase/migrations/20260812000000_add_release_marker.sql",
        "create table public.release_marker (id uuid primary key);",
    )

    report = build_migration_report(
        candidate_sha="c" * 40,
        target=ProductionDatabaseTarget(
            project_ref="production-ref",
            database_host="pooler.supabase.test",
        ),
        candidate_migrations=[candidate],
        applied_migrations=[
            AppliedMigration(
                version="20260812000000",
                name="different_name",
                statements=candidate.statements,
            ),
            AppliedMigration(
                version="20260813000000",
                name="production_only",
                statements=("select 1",),
            ),
        ],
    )

    assert report["status"] == "blocked"
    assert report["stop_reasons"] == [
        "unexpected_applied_migrations",
        "applied_migration_name_drift",
    ]
    assert report["advisories"] == []
    assert report["unexpected_applied_migrations"] == [
        {
            "version": "20260813000000",
            "name": "production_only",
            "statement_count": 1,
            "statements_sha256": AppliedMigration(
                version="20260813000000",
                name="production_only",
                statements=("select 1",),
            )
            .snapshot()
            .statements_sha256,
        }
    ]
    assert report["name_drift"] == [
        {
            "version": "20260812000000",
            "candidate_name": "add_release_marker",
            "applied_name": "different_name",
        }
    ]
    assert report["human_approval"] == "required_for_migration_drift_reconciliation"


def test_post_reconciliation_applied_only_migration_blocks_by_itself() -> None:
    candidate = CandidateMigration.from_source(
        "supabase/migrations/20260812000000_add_release_marker.sql",
        "create table public.release_marker (id uuid primary key);",
    )

    report = build_migration_report(
        candidate_sha="2" * 40,
        target=ProductionDatabaseTarget(
            project_ref="production-ref",
            database_host="pooler.supabase.test",
        ),
        candidate_migrations=[candidate],
        applied_migrations=[
            AppliedMigration(
                version=candidate.version,
                name=candidate.name,
                statements=(candidate.source,),
            ),
            AppliedMigration(
                version="20260813000000",
                name="production_only",
                statements=("select 1",),
            ),
        ],
    )

    assert report["status"] == "blocked"
    assert report["stop_reasons"] == ["unexpected_applied_migrations"]
    assert report["advisories"] == []


def test_untracked_production_history_is_visible_without_blocking_coverage() -> None:
    candidates = [
        CandidateMigration.from_source(
            f"supabase/migrations/20260701{index:06d}_tracked_{index}.sql",
            f"create table public.tracked_{index} (id uuid primary key);",
        )
        for index in range(60)
    ]
    latest = CandidateMigration.from_source(
        "supabase/migrations/20260811210000_delete_withheld_backtest_result.sql",
        "create table public.delete_withheld_backtest_result (id uuid primary key);",
    )
    candidates.append(latest)
    historical_applied = [
        AppliedMigration(
            version=f"20260601{index:06d}",
            name=f"promotion_one_history_{index}",
            statements=(f"select {index}",),
        )
        for index in range(7)
    ]
    historical_mapped = [
        AppliedMigration(
            version=f"20260602{index:06d}",
            name=candidate.name,
            statements=(candidate.source,),
        )
        for index, candidate in enumerate(candidates[5:10])
    ]
    applied = [
        *historical_applied,
        *historical_mapped,
        *[
            AppliedMigration(
                version=candidate.version,
                name=candidate.name,
                statements=(candidate.source,),
            )
            for candidate in candidates[10:]
        ],
    ]

    report = build_migration_report(
        candidate_sha="d" * 40,
        target=ProductionDatabaseTarget(
            project_ref="production-ref",
            database_host="pooler.supabase.test",
        ),
        candidate_migrations=candidates,
        applied_migrations=applied,
        reconciled_candidate_catalog_sha256=(
            migration_gate._candidate_catalog_sha256(candidates)
        ),
    )

    assert report["status"] == "pass"
    assert report["stop_reasons"] == []
    assert report["advisories"] == ["historical_migration_ledger_variance"]
    assert report["latest_candidate_version"] == "20260811210000"
    assert report["latest_applied_version"] == "20260811210000"
    assert report["missing_migrations"] == []
    variance = report["historical_ledger_variance"]
    assert variance["reconciled_through_version"] == "20260811210000"
    assert [mapping["candidate_version"] for mapping in variance["version_mappings"]] == [
        candidate.version for candidate in candidates[5:10]
    ]
    assert [
        migration["version"]
        for migration in variance["candidate_without_ledger_identity"]
    ] == [candidate.version for candidate in candidates[:5]]
    assert [
        migration["version"]
        for migration in variance["applied_without_candidate_identity"]
    ] == [migration.version for migration in historical_applied]
    assert variance["applied_row_surplus"] == 2
    assert report["readback"] == (
        "candidate_migration_coverage_verified_with_historical_ledger_variance"
    )
    assert report["counts"] == {
        "candidate": 61,
        "applied": 63,
        "missing": 0,
        "unexpected": 7,
        "name_drift": 0,
        "content_drift": 0,
        "historical_candidate_without_ledger_identity": 5,
        "historical_applied_without_candidate_identity": 7,
        "applied_row_surplus": 2,
    }
    assert report["migration_apply"] == "never"


def test_candidate_newer_than_reconciled_production_watermark_still_blocks() -> None:
    applied_candidate = CandidateMigration.from_source(
        "supabase/migrations/20260811210000_delete_withheld_backtest_result.sql",
        "create function public.delete_withheld() returns boolean "
        "language sql as 'select true';",
    )
    pending_candidate = CandidateMigration.from_source(
        "supabase/migrations/20260812183000_guest_account_signup_handoffs.sql",
        "create table public.guest_account_signup_handoffs (id uuid primary key);",
    )

    report = build_migration_report(
        candidate_sha="e" * 40,
        target=ProductionDatabaseTarget(
            project_ref="production-ref",
            database_host="pooler.supabase.test",
        ),
        candidate_migrations=[applied_candidate, pending_candidate],
        applied_migrations=[
            AppliedMigration(
                version=applied_candidate.version,
                name=applied_candidate.name,
                statements=(applied_candidate.source,),
            )
        ],
    )

    assert report["status"] == "blocked"
    assert report["stop_reasons"] == ["missing_candidate_migrations"]
    assert [row["version"] for row in report["missing_migrations"]] == [
        pending_candidate.version
    ]


def test_backdated_candidate_change_breaks_the_reconciled_catalog_fingerprint() -> None:
    candidate = CandidateMigration.from_source(
        "supabase/migrations/20260811000000_backdated_release_marker.sql",
        "create table public.backdated_release_marker (id uuid primary key);",
    )

    report = build_migration_report(
        candidate_sha="1" * 40,
        target=ProductionDatabaseTarget(
            project_ref="production-ref",
            database_host="pooler.supabase.test",
        ),
        candidate_migrations=[candidate],
        applied_migrations=[
            AppliedMigration(
                version=candidate.version,
                name=candidate.name,
                statements=(candidate.source,),
            )
        ],
        reconciled_candidate_catalog_sha256="0" * 64,
    )

    assert report["status"] == "blocked"
    assert report["stop_reasons"] == ["historical_candidate_catalog_drift"]
    assert (
        report["historical_ledger_variance"]["candidate_catalog_matches_reconciliation"]
        is False
    )


def test_historical_ledger_change_breaks_the_reconciled_production_fingerprint() -> None:
    candidate = CandidateMigration.from_source(
        "supabase/migrations/20260811210000_delete_withheld_backtest_result.sql",
        "create function public.delete_withheld() returns boolean "
        "language sql as 'select true';",
    )
    applied = AppliedMigration(
        version=candidate.version,
        name=candidate.name,
        statements=(candidate.source,),
    )

    report = build_migration_report(
        candidate_sha="3" * 40,
        target=ProductionDatabaseTarget(
            project_ref="production-ref",
            database_host="pooler.supabase.test",
        ),
        candidate_migrations=[candidate],
        applied_migrations=[applied],
        reconciled_candidate_catalog_sha256=(
            migration_gate._candidate_catalog_sha256([candidate])
        ),
        reconciled_production_ledger_sha256s=("0" * 64,),
    )

    assert report["status"] == "blocked"
    assert report["stop_reasons"] == ["historical_production_ledger_drift"]
    assert (
        report["historical_ledger_variance"]["production_ledger_matches_reconciliation"]
        is False
    )


def _history_through_reconciliation() -> list[CandidateMigration]:
    # The reconciled history now lives in the archive the baseline replaced (#1890).
    root = Path(__file__).resolve().parents[3]
    return [
        CandidateMigration.from_source(
            f"supabase/migrations/{path.name}", path.read_text()
        )
        for path in sorted((root / "supabase" / "migrations_archive").glob("*.sql"))
        if path.name[:14] <= migration_gate._LEDGER_RECONCILIATION_THROUGH
    ]


def _live_tree() -> list[CandidateMigration]:
    root = Path(__file__).resolve().parents[3]
    return [
        CandidateMigration.from_source(
            path.relative_to(root).as_posix(), path.read_bytes().decode("utf-8")
        )
        for path in sorted((root / "supabase" / "migrations").glob("*.sql"))
    ]


def _history_report(applied: list[AppliedMigration]) -> dict[str, Any]:
    # The archived history as the candidate tree held it before the baseline, so the
    # pinned production ledgers of that era stay checked against what they recorded.
    history = _history_through_reconciliation()
    return build_migration_report(
        candidate_sha="4" * 40,
        target=ProductionDatabaseTarget(
            project_ref="production-ref",
            database_host="pooler.supabase.test",
        ),
        candidate_migrations=history,
        applied_migrations=applied,
        reconciled_candidate_catalog_sha256=(
            migration_gate._candidate_catalog_sha256(history)
        ),
        reconciled_production_ledger_sha256s=(
            migration_gate._RECONCILED_PRODUCTION_LEDGER_SHA256S
        ),
    )


def _reset_report(applied: list[AppliedMigration]) -> dict[str, Any]:
    # A reset production (#1789) with the gate's own pins, as main() runs it.
    return build_migration_report(
        candidate_sha="5" * 40,
        target=ProductionDatabaseTarget(
            project_ref="production-ref",
            database_host="pooler.supabase.test",
        ),
        candidate_migrations=_live_tree(),
        applied_migrations=applied,
        reconciled_candidate_catalog_sha256=(
            migration_gate._RECONCILED_CANDIDATE_CATALOG_SHA256
        ),
        reconciled_production_ledger_sha256s=(
            migration_gate._RECONCILED_PRODUCTION_LEDGER_SHA256S
        ),
    )


def test_the_pinned_catalog_is_the_empty_history_the_live_tree_holds() -> None:
    tree = _live_tree()
    assert tree
    assert all(m.version > migration_gate._LEDGER_RECONCILIATION_THROUGH for m in tree)
    assert (
        migration_gate._candidate_catalog_sha256(tree)
        == migration_gate._candidate_catalog_sha256([])
        == migration_gate._RECONCILED_CANDIDATE_CATALOG_SHA256
    )
    assert (
        migration_gate._production_ledger_sha256([])
        in migration_gate._RECONCILED_PRODUCTION_LEDGER_SHA256S
    )


def test_a_reset_production_that_applied_the_live_tree_passes() -> None:
    report = _reset_report(
        [AppliedMigration(m.version, m.name, m.statements) for m in _live_tree()]
    )

    assert report["status"] == "pass"
    assert report["stop_reasons"] == []
    assert report["advisories"] == []
    assert report["readback"] == "migration_ledger_parity_verified"


def test_a_reset_production_with_a_ledger_row_the_tree_lacks_blocks() -> None:
    applied = [AppliedMigration(m.version, m.name, m.statements) for m in _live_tree()]
    applied.append(AppliedMigration("20261110170000", "not_in_the_tree", ("select 1",)))

    report = _reset_report(applied)

    assert report["status"] == "blocked"
    assert report["stop_reasons"] == ["unexpected_applied_migrations"]


def test_a_ledger_that_recorded_exactly_the_reconciled_history_passes() -> None:
    history = _history_through_reconciliation()
    report = _history_report(
        [AppliedMigration(m.version, m.name, m.statements) for m in history]
    )

    assert report["status"] == "pass"
    assert report["historical_ledger_variance"][
        "candidate_catalog_matches_reconciliation"
    ]
    assert report["historical_ledger_variance"][
        "production_ledger_matches_reconciliation"
    ]


@pytest.mark.parametrize("change", ["drop_row", "edit_statements", "rename"])
def test_any_other_history_still_breaks_the_production_fingerprint(change: str) -> None:
    applied = [
        AppliedMigration(m.version, m.name, m.statements)
        for m in _history_through_reconciliation()
    ]
    last = applied[-1]
    applied[-1:] = {
        "drop_row": [],
        "edit_statements": [
            AppliedMigration(last.version, last.name, (*last.statements, "select 1"))
        ],
        "rename": [
            AppliedMigration(last.version, f"{last.name}_renamed", last.statements)
        ],
    }[change]

    report = _history_report(applied)

    assert "historical_production_ledger_drift" in report["stop_reasons"]


def test_blank_applied_migration_name_blocks_as_drift() -> None:
    candidate = CandidateMigration.from_source(
        "supabase/migrations/20260812000000_add_release_marker.sql",
        "create table public.release_marker (id uuid primary key);",
    )

    report = build_migration_report(
        candidate_sha="c" * 40,
        target=ProductionDatabaseTarget(
            project_ref="production-ref",
            database_host="pooler.supabase.test",
        ),
        candidate_migrations=[candidate],
        applied_migrations=[
            AppliedMigration(
                version="20260812000000",
                name="",
                statements=candidate.statements,
            ),
        ],
    )

    assert report["status"] == "blocked"
    assert report["stop_reasons"] == ["applied_migration_name_drift"]
    assert report["name_drift"] == [
        {
            "version": "20260812000000",
            "candidate_name": "add_release_marker",
            "applied_name": "",
        }
    ]


def test_same_version_and_name_with_different_statements_blocks() -> None:
    candidate = CandidateMigration.from_source(
        "supabase/migrations/20260812000000_add_release_marker.sql",
        "create table public.release_marker (id uuid primary key);",
    )
    applied = AppliedMigration(
        version=candidate.version,
        name=candidate.name,
        statements=("create table public.release_marker (id text primary key)",),
    )

    report = build_migration_report(
        candidate_sha="d" * 40,
        target=ProductionDatabaseTarget(
            project_ref="production-ref",
            database_host="pooler.supabase.test",
        ),
        candidate_migrations=[candidate],
        applied_migrations=[applied],
        reconciled_candidate_catalog_sha256=(
            migration_gate._candidate_catalog_sha256([candidate])
        ),
    )

    assert report["status"] == "blocked"
    assert report["stop_reasons"] == ["applied_migration_content_drift"]
    assert report["content_drift"] == [
        {
            "version": candidate.version,
            "reason": "statements_mismatch",
            "candidate_statement_count": 1,
            "candidate_statements_sha256": candidate.statements_sha256,
            "applied_statement_count": 1,
            "applied_statements_sha256": applied.snapshot().statements_sha256,
        }
    ]


def test_reconciled_historical_content_drift_is_reported_without_blocking() -> None:
    candidate = CandidateMigration.from_source(
        "supabase/migrations/20260811210000_delete_withheld_backtest_result.sql",
        "create function public.delete_withheld() returns boolean "
        "language sql as 'select true';",
    )
    applied = AppliedMigration(
        version=candidate.version,
        name=candidate.name,
        statements=("select 'hand-reconciled history'",),
    )

    report = build_migration_report(
        candidate_sha="f" * 40,
        target=ProductionDatabaseTarget(
            project_ref="production-ref",
            database_host="pooler.supabase.test",
        ),
        candidate_migrations=[candidate],
        applied_migrations=[applied],
    )

    assert report["status"] == "pass"
    assert report["stop_reasons"] == []
    assert report["content_drift"] == []
    assert report["advisories"] == ["historical_migration_ledger_variance"]
    assert report["historical_ledger_variance"]["content_drift"] == [
        {
            "version": candidate.version,
            "reason": "statements_mismatch",
            "candidate_statement_count": len(candidate.statements),
            "candidate_statements_sha256": candidate.statements_sha256,
            "applied_statement_count": 1,
            "applied_statements_sha256": applied.snapshot().statements_sha256,
        }
    ]


def test_missing_applied_statement_history_blocks_content_parity() -> None:
    candidate = CandidateMigration.from_source(
        "supabase/migrations/20260812000000_add_release_marker.sql",
        "create table public.release_marker (id uuid primary key);",
    )

    report = build_migration_report(
        candidate_sha="e" * 40,
        target=ProductionDatabaseTarget(
            project_ref="production-ref",
            database_host="pooler.supabase.test",
        ),
        candidate_migrations=[candidate],
        applied_migrations=[
            AppliedMigration(
                version=candidate.version,
                name=candidate.name,
                statements=None,
            )
        ],
    )

    assert report["status"] == "blocked"
    assert report["stop_reasons"] == ["applied_migration_content_drift"]
    assert report["content_drift"][0]["reason"] == "missing_applied_statements"


def test_candidate_statement_history_matches_supabase_split_boundaries() -> None:
    candidate = CandidateMigration.from_source(
        "supabase/migrations/20260812000000_add_release_marker.sql",
        """-- setup; comment
create table public.release_marker (
  label text default 'semi;colon',
  check (label <> ';')
);
create function public.marker() returns void language plpgsql as $body$
begin
  perform 'inside;body';
end;
$body$;
/* trailing; comment */ grant select on public.release_marker to authenticated;;
""",
    )

    assert candidate.statements == (
        """-- setup; comment
create table public.release_marker (
  label text default 'semi;colon',
  check (label <> ';')
)""",
        """create function public.marker() returns void language plpgsql as $body$
begin
  perform 'inside;body';
end;
$body$""",
        "/* trailing; comment */ grant select on public.release_marker to authenticated",
    )


def test_candidate_statement_history_keeps_begin_atomic_together() -> None:
    candidate = CandidateMigration.from_source(
        "supabase/migrations/20260812000000_add_release_marker.sql",
        """create function public.marker() returns void language sql
begin atomic
  select 1;
  select 2;
end;
select 3;
""",
    )

    assert candidate.statements == (
        """create function public.marker() returns void language sql
begin atomic
  select 1;
  select 2;
end""",
        "select 3",
    )


@pytest.mark.parametrize(
    ("opening", "atomic"),
    [("begin atomic", True), ("BEGIN\n\t  Atomic", True), ("xbegin atomic", False),
     ("_begin atomic", False), ("beginatomic", False)],
)  # fmt: skip
def test_only_a_whole_begin_atomic_opens_an_atomic_body(
    opening: str, atomic: bool
) -> None:
    candidate = CandidateMigration.from_source(
        "supabase/migrations/20260812000000_add_release_marker.sql",
        f"{opening}\n  select 1;\n  select 2;\nend;\nselect 3;",
    )

    assert len(candidate.statements) == (2 if atomic else 4)


def test_candidate_statement_history_accepts_unicode_dollar_tags() -> None:
    candidate = CandidateMigration.from_source(
        "supabase/migrations/20260812000000_add_release_marker.sql",
        """create function public.marker() returns void language plpgsql as $café２$
begin
  perform 1;
end;
$café２$;
select 2;
""",
    )

    assert candidate.statements == (
        """create function public.marker() returns void language plpgsql as $café２$
begin
  perform 1;
end;
$café２$""",
        "select 2",
    )


def test_duplicate_candidate_version_fails_closed() -> None:
    first = CandidateMigration.from_source(
        "supabase/migrations/20260812000000_first.sql",
        "create table public.first (id uuid primary key);",
    )
    second = CandidateMigration.from_source(
        "supabase/migrations/20260812000000_second.sql",
        "create table public.second (id uuid primary key);",
    )

    with pytest.raises(MigrationGateError, match="duplicate candidate"):
        build_migration_report(
            candidate_sha="d" * 40,
            target=ProductionDatabaseTarget(
                project_ref="production-ref",
                database_host="pooler.supabase.test",
            ),
            candidate_migrations=[first, second],
            applied_migrations=[],
        )


def test_classifier_is_conservative_and_ignores_function_body_deletes() -> None:
    contract_source = """
    create or replace function public.remove_row() returns void
    language plpgsql as $$
    begin
        delete from public.rows;
    end;
    $$;
    """

    assert classify_migration(contract_source) == (
        "contract-replacing",
        "expand_contract_or_maintenance_required",
    )
    assert classify_migration(contract_source.replace(" or replace", "")) == (
        "additive",
        "human_review_and_live_readback",
    )
    assert classify_migration("alter table public.rows drop column legacy;") == (
        "destructive",
        "maintenance_backup_and_founder_approval_required",
    )
    assert classify_migration("drop table public.rows;") == (
        "destructive",
        "maintenance_backup_and_founder_approval_required",
    )
    assert classify_migration("drop function public.old_contract();") == (
        "destructive",
        "maintenance_backup_and_founder_approval_required",
    )
    assert classify_migration(
        "with old_rows as (select id from public.rows) "
        "delete from public.rows where id in (select id from old_rows);"
    ) == (
        "destructive",
        "maintenance_backup_and_founder_approval_required",
    )
    assert classify_migration("alter table public.rows enable row level security;") == (
        "contract-replacing",
        "expand_contract_or_maintenance_required",
    )


@pytest.mark.parametrize(
    "source",
    [
        "drop view public.old_view;",
        "drop policy old_policy on public.rows;",
        "alter table public.rows drop constraint rows_legacy_key;",
        (
            "alter table public.rows "
            "add column replacement text, drop constraint rows_legacy_key;"
        ),
    ],
)
def test_classifier_marks_top_level_object_removal_destructive(source: str) -> None:
    assert classify_migration(source) == (
        "destructive",
        "maintenance_backup_and_founder_approval_required",
    )


@pytest.mark.parametrize(
    "source",
    [
        "do $$ begin delete from public.rows; end $$;",
        "do $migration$ begin perform public.rebuild_rows(); end $migration$;",
    ],
)
def test_classifier_marks_executable_do_blocks_destructive(source: str) -> None:
    assert classify_migration(source) == (
        "destructive",
        "maintenance_backup_and_founder_approval_required",
    )


@pytest.mark.parametrize(
    ("source", "classification"),
    [
        (
            "alter table public.rows "
            "add column replacement text, add constraint replacement_present "
            "check (replacement is not null);",
            "additive",
        ),
        (
            "alter table public.rows add column replacement text, "
            "alter column existing set not null;",
            "contract-replacing",
        ),
        (
            "alter table public.rows add column replacement text, "
            "rename column existing to legacy;",
            "contract-replacing",
        ),
    ],
)
def test_classifier_only_accepts_pure_alter_table_add_actions(
    source: str,
    classification: str,
) -> None:
    expected_requirement = (
        "human_review_and_live_readback"
        if classification == "additive"
        else "expand_contract_or_maintenance_required"
    )

    assert classify_migration(source) == (classification, expected_requirement)


def test_gate_uses_the_cuadrao_api_ref_when_an_earlier_service_declares_another(
    tmp_path: Path,
) -> None:
    decoy_ref = "b" * 20
    production_ref = "a" * 20
    repo, candidate_sha = _candidate_repo(
        tmp_path,
        project_ref=production_ref,
        render_text=(
            "services:\n"
            "  - type: web\n"
            "    name: decoy-api\n"
            "    envVars:\n"
            "      - key: SUPABASE_URL\n"
            f"        value: https://{decoy_ref}.supabase.co\n"
            "  - type: web\n"
            "    name: cuadrao-api\n"
            "    envVars:\n"
            "      - key: SUPABASE_URL\n"
            f"        value: https://{production_ref}.supabase.co\n"
        ),
    )

    contract = load_gate_contract(repo, candidate_sha)

    assert contract.project_ref == production_ref


@pytest.mark.parametrize("stage_ref", ["b" * 20, "a" * 20, ""])
def test_gate_uses_pinned_staging_project_and_manifest_service(tmp_path, stage_ref):
    repo, trusted_sha = _candidate_repo(
        tmp_path, project_ref="a" * 20, staging_ref=stage_ref
    )
    if stage_ref == "b" * 20:
        target = load_gate_contract(repo, trusted_sha, target="staging")
        assert target.project_ref == stage_ref
        assert target.service_id == "srv-fixturestage0"
    else:
        with pytest.raises(MigrationGateError, match="staging project"):
            load_gate_contract(repo, trusted_sha, target="staging")


def test_gate_binds_production_to_the_service_id_not_the_service_name(tmp_path):
    repo, trusted_sha = _candidate_repo(tmp_path, project_ref="a" * 20)

    target = load_gate_contract(repo, trusted_sha)

    assert target == migration_gate.MigrationGateContract(
        "a" * 20, "srv-fixtureproduction0"
    )


@pytest.mark.parametrize(
    "production_ids",
    [
        "",
        'ARGUS_PRIVATE_LAUNCH_API_SERVICE_ID="cuadrao-api"\n',
        'ARGUS_PRIVATE_LAUNCH_API_SERVICE_ID="srv-fixturestage0"\n',
        'ARGUS_PRIVATE_LAUNCH_API_SERVICE_ID="srv-one"\n'
        'ARGUS_PRIVATE_LAUNCH_API_SERVICE_ID="srv-two"\n',
    ],
    ids=["missing", "a-name", "the-staging-id", "two-ids"],
)
def test_gate_refuses_a_production_service_id_it_cannot_trust(tmp_path, production_ids):
    repo, trusted_sha = _candidate_repo(
        tmp_path, project_ref="a" * 20, production_ids=production_ids
    )

    with pytest.raises(MigrationGateError, match="API service id"):
        load_gate_contract(repo, trusted_sha)


def test_gate_refuses_a_render_yaml_with_no_cuadrao_api_block(
    tmp_path: Path,
) -> None:
    repo, candidate_sha = _candidate_repo(
        tmp_path,
        project_ref="a" * 20,
        render_text=(
            "services:\n"
            "  - type: web\n"
            "    name: decoy-api\n"
            "    envVars:\n"
            "      - key: SUPABASE_URL\n"
            f"        value: https://{'b' * 20}.supabase.co\n"
        ),
    )

    with pytest.raises(MigrationGateError, match="does not declare cuadrao-api"):
        load_gate_contract(repo, candidate_sha)


def test_candidate_and_contract_are_read_from_exact_git_commit(
    tmp_path: Path,
) -> None:
    repo, candidate_sha = _candidate_repo(tmp_path, project_ref="a" * 20)
    migration_path = (
        repo / "supabase" / "migrations" / "20260812000000_add_release_marker.sql"
    )
    migration_path.write_text(
        "drop table public.release_marker;\n",
        encoding="utf-8",
    )

    migrations = read_candidate_migrations(repo, candidate_sha)
    contract = load_gate_contract(repo, candidate_sha)

    assert [migration.source for migration in migrations] == [
        "create table public.release_marker (id uuid primary key);\n"
    ]
    assert contract.project_ref == "a" * 20
    with pytest.raises(MigrationGateError, match="40-character"):
        read_candidate_migrations(repo, candidate_sha[:8])


def test_applied_migrations_are_read_in_one_verified_read_only_transaction() -> None:
    calls: dict[str, Any] = {}

    class FakeCursor:
        def __init__(self) -> None:
            self.queries: list[str] = []

        def __enter__(self) -> FakeCursor:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def execute(self, query: str) -> None:
            self.queries.append(query)

        def fetchone(self) -> tuple[object, ...]:
            if self.queries[-1].startswith("select rolsuper"):
                return (False, False, False, False)
            return ("on",)

        def fetchall(self) -> list[tuple[object, ...]]:
            return [
                ("20260811000000", "first", ["create table first (id uuid)"]),
                ("20260812000000", "second", ["create table second (id uuid)"]),
            ]

    class FakeConnection:
        def __init__(self) -> None:
            self.cursor_instance = FakeCursor()
            self.closed = False

        def cursor(self) -> FakeCursor:
            return self.cursor_instance

        def close(self) -> None:
            self.closed = True

    connection = FakeConnection()

    def connect(database_url: str, **kwargs: object) -> FakeConnection:
        calls["database_url"] = database_url
        calls["kwargs"] = kwargs
        return connection

    applied = read_applied_migrations(
        "postgresql://postgres:do-not-print@db.example.test/postgres",
        ssl_root_cert="/operator/production-supabase-ca.crt",
        connect_factory=connect,
    )

    assert applied == [
        AppliedMigration(
            version="20260811000000",
            name="first",
            statements=("create table first (id uuid)",),
        ),
        AppliedMigration(
            version="20260812000000",
            name="second",
            statements=("create table second (id uuid)",),
        ),
    ]
    assert calls["kwargs"] == {
        "application_name": "argus-production-migration-gate",
        "autocommit": True,
        "connect_timeout": 10,
        "gssencmode": "disable",
        "sslmode": "verify-full",
        "sslrootcert": "/operator/production-supabase-ca.crt",
    }
    queries = connection.cursor_instance.queries
    assert queries[:3] == [
        "begin transaction read only",
        "show transaction_read_only",
        "set local statement_timeout = '10s'",
    ]
    assert "'INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'" in queries[3]
    assert "pg_catalog.pg_auth_members" in queries[3]
    assert queries[4:] == [
        "select version, coalesce(name, ''), statements "
        "from supabase_migrations.schema_migrations order by version",
        "rollback",
    ]
    assert connection.closed is True


def test_applied_migrations_fail_closed_when_read_only_is_not_established() -> None:
    class ReadWriteCursor:
        def __init__(self) -> None:
            self.queries: list[str] = []

        def __enter__(self) -> ReadWriteCursor:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def execute(self, query: str) -> None:
            self.queries.append(query)

        def fetchone(self) -> tuple[str]:
            return ("off",)

        def fetchall(self) -> list[tuple[object, ...]]:
            pytest.fail("the ledger must not be read without read-only proof")

    class ReadWriteConnection:
        def __init__(self) -> None:
            self.cursor_instance = ReadWriteCursor()

        def cursor(self) -> ReadWriteCursor:
            return self.cursor_instance

        def close(self) -> None:
            return None

    connection = ReadWriteConnection()

    with pytest.raises(
        MigrationGateError,
        match="production database transaction did not enter read-only mode",
    ):
        read_applied_migrations(
            "postgresql://postgres:do-not-print@db.example.test/postgres",
            ssl_root_cert="/operator/production-supabase-ca.crt",
            connect_factory=lambda *_args, **_kwargs: connection,
        )

    assert connection.cursor_instance.queries == [
        "begin transaction read only",
        "show transaction_read_only",
        "rollback",
    ]


def test_applied_migrations_reject_malformed_statement_history() -> None:
    connection = _FakeConnection(
        [("20260812000000", "release_marker", "not-a-text-array")]
    )

    with pytest.raises(MigrationGateError, match="malformed statements"):
        read_applied_migrations(
            "postgresql://postgres:do-not-print@db.example.test/postgres",
            ssl_root_cert="/operator/production-supabase-ca.crt",
            connect_factory=lambda *_args, **_kwargs: connection,
        )


def test_migration_apply_is_never_for_pass_block_and_advisory_reports() -> None:
    candidate = CandidateMigration.from_source(
        "supabase/migrations/20260812000000_add_release_marker.sql",
        "create table public.release_marker (id uuid primary key);",
    )
    target = ProductionDatabaseTarget(
        project_ref="production-ref",
        database_host="pooler.supabase.test",
    )
    reports = [
        build_migration_report(
            candidate_sha="a" * 40,
            target=target,
            candidate_migrations=[candidate],
            applied_migrations=[],
        ),
        build_migration_report(
            candidate_sha="b" * 40,
            target=target,
            candidate_migrations=[candidate],
            applied_migrations=[
                AppliedMigration(
                    version=candidate.version,
                    name=candidate.name,
                    statements=candidate.statements,
                )
            ],
        ),
        build_migration_report(
            candidate_sha="c" * 40,
            target=target,
            candidate_migrations=[candidate],
            applied_migrations=[
                AppliedMigration(
                    version="20260811000000",
                    name="manual_repair",
                    statements=("select 1",),
                ),
                AppliedMigration(
                    version=candidate.version,
                    name=candidate.name,
                    statements=candidate.statements,
                ),
            ],
        ),
    ]

    assert {report["status"] for report in reports} == {"blocked", "pass"}
    assert {report["migration_apply"] for report in reports} == {"never"}


@pytest.mark.skipif(
    not os.getenv("ARGUS_DISPOSABLE_DATABASE_URL", "").strip(),
    reason="disposable PostgreSQL is not configured",
)
def test_gate_read_only_transaction_rejects_a_real_postgres_write() -> None:
    import psycopg

    connection = psycopg.connect(
        os.environ["ARGUS_DISPOSABLE_DATABASE_URL"],
        autocommit=True,
    )
    try:
        with connection.cursor() as cursor:
            migration_gate._begin_read_only_transaction(cursor)
            try:
                with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
                    cursor.execute(
                        "create table public.argus_migration_gate_write_probe "
                        "(id integer)"
                    )
            finally:
                cursor.execute("rollback")
    finally:
        connection.close()


@pytest.mark.skipif(
    not os.getenv("ARGUS_DISPOSABLE_DATABASE_URL", "").strip(),
    reason="disposable PostgreSQL is not configured",
)
def test_gate_fails_closed_when_real_postgres_cannot_begin_read_only() -> None:
    import psycopg

    connection = psycopg.connect(
        os.environ["ARGUS_DISPOSABLE_DATABASE_URL"],
        autocommit=False,
    )
    with connection.cursor() as cursor:
        with pytest.raises(psycopg.errors.UndefinedTable):
            cursor.execute("select * from public.argus_migration_gate_missing_fixture")

    with pytest.raises(
        MigrationGateError,
        match="production migration ledger read failed",
    ) as error:
        read_applied_migrations(
            "postgresql://postgres:do-not-print@db.example.test/postgres",
            ssl_root_cert="/operator/production-supabase-ca.crt",
            connect_factory=lambda *_args, **_kwargs: connection,
        )

    assert isinstance(error.value.__cause__, psycopg.errors.InFailedSqlTransaction)


class DriverError(Exception):
    def __init__(self, message: str, sqlstate: str) -> None:
        super().__init__(message)
        self.sqlstate = sqlstate


def _ledger_failures() -> list[Any]:
    from psycopg import OperationalError
    from psycopg import errors as pg_errors

    return [
        pytest.param(
            lambda secret, host: pg_errors.InvalidPassword(
                f'password authentication failed for user "{secret}" on {host}'
            ),
            "authentication, SQLSTATE 28P01, InvalidPassword",
            id="invalid-password",
        ),
        pytest.param(
            lambda secret, host: pg_errors.InvalidAuthorizationSpecification(
                f'role "{secret}" is not permitted to log in to {host}'
            ),
            "authentication, SQLSTATE 28000, InvalidAuthorizationSpecification",
            id="invalid-authorization",
        ),
        pytest.param(
            lambda secret, host: pg_errors.InsufficientPrivilege(
                f"permission denied for schema of {secret} on {host}"
            ),
            "privilege, SQLSTATE 42501, InsufficientPrivilege",
            id="insufficient-privilege",
        ),
        pytest.param(
            lambda secret, host: pg_errors.ConnectionFailure(
                f"server {host} dropped the session for {secret}"
            ),
            "connection, SQLSTATE 08006, ConnectionFailure",
            id="connection-failure",
        ),
        pytest.param(
            lambda secret, host: pg_errors.lookup("XX000")(
                f"internal error at {host} for {secret}"
            ),
            "SQLSTATE XX000, InternalError_",
            id="unmapped-sqlstate",
        ),
        pytest.param(
            lambda secret, host: OperationalError(
                f'connection failed: connection to server at "{host}", port 6543 '
                f'failed: FATAL:  password authentication failed for user "{secret}"'
            ),
            "authentication, OperationalError",
            id="libpq-login",
        ),
        pytest.param(
            lambda secret, host: OperationalError(
                f'connection failed: connection to server at "{host}" failed: '
                f"SSL error: certificate verify failed: {secret}"
            ),
            "tls, OperationalError",
            id="libpq-tls",
        ),
        pytest.param(
            lambda secret, host: OperationalError(
                f'connection is bad: could not translate host name "{host}" '
                f"to address: {secret}"
            ),
            "connection, OperationalError",
            id="libpq-dns",
        ),
        pytest.param(
            lambda _secret, _host: pg_errors.ConnectionTimeout(
                "connection timeout expired"
            ),
            "connection, ConnectionTimeout",
            id="connect-timeout",
        ),
        pytest.param(
            lambda secret, host: DriverError(f"{host} {secret}", sqlstate=secret),
            "DriverError",
            id="sqlstate-not-a-code",
        ),
        pytest.param(
            lambda secret, _host: RuntimeError(f"driver failed with password {secret}"),
            "RuntimeError",
            id="unknown-driver-failure",
        ),
    ]


@pytest.mark.parametrize("failure,detail", _ledger_failures())
def test_read_names_the_ledger_failure_kind_without_leaking_secrets(
    faker: Any, failure: Any, detail: str
) -> None:
    secret = faker.password()
    host = faker.hostname()

    def fail_connect(*_args: object, **_kwargs: object) -> _FakeConnection:
        raise failure(secret, host)

    with pytest.raises(MigrationGateError) as exc:
        read_applied_migrations(
            "postgresql://reader:placeholder@db.invalid/postgres",
            ssl_root_cert="/synthetic/ca.crt",
            connect_factory=fail_connect,
        )

    assert str(exc.value) == f"production migration ledger read failed ({detail})"
    assert secret not in str(exc.value)
    assert host not in str(exc.value)


def test_checkout_guard_rejects_head_changes(tmp_path: Path) -> None:
    repo, candidate_sha = _candidate_repo(tmp_path, project_ref="a" * 20)
    subprocess.run(
        ["git", "commit", "--allow-empty", "-qm", "new head"], cwd=repo, check=True
    )
    with pytest.raises(MigrationGateError, match="checkout HEAD does not match"):
        migration_gate._verify_checkout_head(repo, candidate_sha)


def test_checkout_guard_rejects_tracked_changes(tmp_path: Path) -> None:
    repo, candidate_sha = _candidate_repo(tmp_path, project_ref="a" * 20)
    (repo / "render.yaml").write_text("modified")
    with pytest.raises(MigrationGateError, match="checkout has tracked changes"):
        migration_gate._verify_checkout_head(repo, candidate_sha)


def _candidate_repo(
    tmp_path: Path,
    *,
    project_ref: str,
    render_text: str | None = None,
    staging_ref: str = "s" * 20,
    production_ids: str = 'ARGUS_PRIVATE_LAUNCH_API_SERVICE_ID="srv-fixtureproduction0"\n',
) -> tuple[Path, str]:
    repo = tmp_path / "candidate-repo"
    migration_path = (
        repo / "supabase" / "migrations" / "20260812000000_add_release_marker.sql"
    )
    render_path = repo / "render.yaml"
    migration_path.parent.mkdir(parents=True)
    migration_path.write_text(
        "create table public.release_marker (id uuid primary key);\n",
        encoding="utf-8",
    )
    render_path.write_text(
        render_text
        or (
            "services:\n"
            "  - type: web\n"
            "    name: cuadrao-api\n"
            "    envVars:\n"
            "      - key: SUPABASE_URL\n"
            f"        value: https://{project_ref}.supabase.co\n"
        ),
        encoding="utf-8",
    )
    ids_path = repo / ".github" / "argus-env.sh"
    ids_path.parent.mkdir(parents=True)
    ids_path.write_text(production_ids, encoding="utf-8")
    manifest_path = repo / "scripts" / "ops" / "staging_env_manifest.json"
    manifest_path.parent.mkdir(parents=True)
    manifest_path.write_text(
        json.dumps(
            {
                "services": {
                    "api": {
                        "service_id": "srv-fixturestage0",
                        "service_name": "fixture-stage-api",
                        "production": {"service_name": "cuadrao-api"},
                    },
                    "web": {
                        "entries": [
                            {
                                "name": "CUADRAO_AUTH_EMAIL_PROJECT_REF",
                                "kind": "plain",
                                "value": staging_ref,
                                "production": {"value": project_ref},
                            }
                        ]
                    },
                }
            }
        ),
        encoding="utf-8",
    )
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(
        ["git", "config", "user.email", "migration-gate@example.test"],
        cwd=repo,
        check=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Migration Gate Test"],
        cwd=repo,
        check=True,
    )
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(
        ["git", "commit", "-qm", "test fixture"],
        cwd=repo,
        check=True,
    )
    candidate_sha = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    return repo, candidate_sha


class _FakeCursor:
    def __init__(self, rows: list[tuple[object, ...]]) -> None:
        self._rows = rows
        self.queries: list[str] = []
        self.privileges: tuple[object, ...] | None = (False, False, False, False)

    def __enter__(self) -> _FakeCursor:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def execute(self, query: str) -> None:
        self.queries.append(query)

    def fetchone(self) -> tuple[object, ...] | None:
        if self.queries[-1].startswith("select rolsuper"):
            return self.privileges
        return ("on",)

    def fetchall(self) -> list[tuple[object, ...]]:
        return self._rows


class _FakeConnection:
    def __init__(self, rows: list[tuple[object, ...]]) -> None:
        self._cursor = _FakeCursor(rows)

    def cursor(self) -> _FakeCursor:
        return self._cursor

    def close(self) -> None:
        return None


@pytest.fixture
def privilege_connection() -> _FakeConnection:
    return _FakeConnection([])


@pytest.mark.parametrize(
    "privileges,expected_exit",
    [
        ((False, False, False, False), 1),
        ((True, False, False, False), 2),
        ((False, True, False, False), 2),
        ((False, False, True, False), 2),
        ((False, False, False, True), 2),
        ((False, False, None, False), 2),
        ((False, False), 2),
        (None, 2),
    ],
)
def test_role_privileges_are_proven_before_ledger_read(
    privilege_connection: _FakeConnection,
    privileges: tuple[object, ...] | None,
    expected_exit: int,
) -> None:
    cursor = privilege_connection._cursor
    cursor.privileges = privileges

    def read():
        return read_applied_migrations(
            "postgresql://reader:placeholder@db.invalid/postgres",
            ssl_root_cert="/synthetic/ca.crt",
            connect_factory=lambda *_args, **_kwargs: privilege_connection,
        )

    if expected_exit == 1:
        assert read() == []
    else:
        with pytest.raises(MigrationGateError, match="not proven least-privilege"):
            read()
    ledger_queries = [q for q in cursor.queries if "order by version" in q]
    assert bool(ledger_queries) is (expected_exit == 1)
    assert cursor.queries[-1] == "rollback"


@pytest.mark.parametrize("pending", [False, True])
def test_trusted_checkout_reads_only_candidate_migration_objects(
    tmp_path: Path,
    faker: Any,
    pending: bool,
) -> None:
    repo, trusted_sha = _candidate_repo(tmp_path, project_ref="a" * 20)
    baseline = read_candidate_migrations(repo, trusted_sha)[0]
    (repo / "render.yaml").write_text("candidate configuration is not trusted\n")
    (repo / "candidate_only.txt").write_text(faker.sentence())
    if pending:
        (repo / "supabase/migrations/20260813000000_pending.sql").write_text(
            "create table public.pending_marker (id integer);"
        )
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "candidate fixture"], cwd=repo, check=True)
    candidate_sha = subprocess.check_output(
        ["git", "rev-parse", "HEAD"],
        cwd=repo,
        text=True,
    ).strip()
    subprocess.run(["git", "checkout", "--detach", trusted_sha], cwd=repo, check=True)
    migration_gate._verify_checkout_head(repo, trusted_sha)
    contract = load_gate_contract(repo, trusted_sha)
    report = build_migration_report(
        candidate_sha=candidate_sha,
        target=ProductionDatabaseTarget(contract.project_ref, "not_exported"),
        candidate_migrations=read_candidate_migrations(repo, candidate_sha),
        applied_migrations=[
            AppliedMigration(baseline.version, baseline.name, baseline.statements)
        ],
    )
    assert report["status"] == ("blocked" if pending else "pass")
    assert report["candidate_sha"] == candidate_sha
    assert not (repo / "candidate_only.txt").exists()
    assert (
        subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            cwd=repo,
            text=True,
        ).strip()
        == trusted_sha
    )


@pytest.fixture
def operator_git_environment(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    faker: Any,
) -> dict[str, str]:
    allowed = {
        "HOME": str(tmp_path / "operator-home"),
        "PATH": str(tmp_path / "operator-bin") + os.pathsep + os.defpath,
        "XDG_CONFIG_HOME": str(tmp_path / "operator-config"),
        "GIT_CONFIG_GLOBAL": str(tmp_path / "operator.gitconfig"),
    }
    for key, value in allowed.items():
        monkeypatch.setenv(key, value)
    for key in (
        "CUADRAO_PRODUCTION_LEDGER_READ_URL",
        "GH_TOKEN",
        "GITHUB_TOKEN",
        "PGPASSWORD",
        "UNRELATED_SECRET",
        "GIT_CONFIG_PARAMETERS",
    ):
        monkeypatch.setenv(key, faker.password())
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "1")
    return allowed


@pytest.mark.parametrize(
    "args",
    [
        ("status",),
        ("rev-parse", "HEAD"),
        ("show", "a" * 40 + ":render.yaml"),
        ("ls-tree", "-r", "a" * 40),
    ],
)
def test_gate_git_commands_do_not_inherit_ledger_credentials(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    operator_git_environment: dict[str, str],
    args: tuple[str, ...],
) -> None:
    environments: list[dict[str, str] | None] = []

    def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        environments.append(kwargs.get("env"))
        return subprocess.CompletedProcess(command, 0, b"fixture", b"")

    monkeypatch.setattr(migration_gate.subprocess, "run", run)
    assert migration_gate._run_git(tmp_path, *args) == b"fixture"
    assert environments == [{"GIT_TERMINAL_PROMPT": "0"}]
