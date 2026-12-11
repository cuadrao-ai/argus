"""Pending deletion preview and apply use different, guarded paths."""

from __future__ import annotations

import json
from contextlib import nullcontext
from unittest.mock import Mock

import pytest
from psycopg.conninfo import conninfo_to_dict

from scripts.ops import render_operator_job as jobs
from tests.test_apply_approved_migrations import REF, SHA
from tests.test_render_maintenance_jobs import render_env  # noqa: F401

_ARGS = ["--build-sha", SHA, "resume-account-deletions", "--limit", "7"]


@pytest.mark.parametrize("flags", [[], ["--check-only"]])
def test_resume_check_only_counts_the_work_and_never_builds_the_write_service(
    monkeypatch, capsys, flags
) -> None:
    from argus.domain.account_deletion import service
    from argus.domain.business import close_mail, purge

    db = Mock()
    db.transaction.return_value = nullcontext()
    monkeypatch.setattr(jobs, "_open_job_db", lambda *_: nullcontext(db))
    monkeypatch.setattr(
        jobs, "_deletion_service", lambda *_: pytest.fail("write service")
    )
    accounts = Mock(return_value=["synthetic-account"])
    purges = Mock(return_value=[("synthetic-business",)])
    reminders = Mock(return_value=[("synthetic-reminder",), ("another-reminder",)])
    monkeypatch.setattr(service, "resume_candidates", accounts)
    monkeypatch.setattr(purge, "purge_candidates", purges)
    monkeypatch.setattr(close_mail, "purge_reminder_candidates", reminders)

    assert jobs.main([*_ARGS, *flags]) == 0
    db.execute.assert_called_once_with("SET TRANSACTION READ ONLY")
    assert accounts.call_args.kwargs["limit"] == 7
    purges.assert_called_once_with(db, limit=7)
    reminders.assert_called_once_with(db)
    out = capsys.readouterr().out
    assert "synthetic-account" not in out
    assert "synthetic-business" not in out
    assert json.loads(out.splitlines()[-1]) == {
        "check_only": True,
        "would_resume_accounts": 1,
        "would_attempt_business_purges": 1,
        "businesses_in_reminder_window": 2,
    }


@pytest.mark.parametrize(
    ("result", "code"),
    [
        ({"resumed": 2, "done": 1, "pending": 1, "failed": 0, "busy": 1}, 0),
        ({"resumed": 1, "done": 0, "pending": 0, "failed": 1, "busy": 0}, 1),
    ],
)
def test_apply_reuses_deletion_service_with_the_same_tls_and_project(
    monkeypatch, capsys, result, code
) -> None:
    from argus.api import account_deletion_runtime, business_database
    from argus.domain import supabase_gateway

    monkeypatch.setenv(
        "DATABASE_URL",
        f"postgresql://postgres.{REF}:fixture-password%3A6543%40tag"
        "@ops-fixture.pooler.supabase.com:6543/postgres",
    )
    db = Mock()
    monkeypatch.setattr(jobs, "_open_job_db", lambda *_: nullcontext(db))
    service = Mock()
    service.resume_pending.return_value = result
    build = Mock(return_value=service)
    client = Mock()
    create = Mock(return_value=client)
    close_pool = Mock()
    monkeypatch.setattr(account_deletion_runtime, "build_service", build)
    monkeypatch.setattr(supabase_gateway, "create_client", create)
    monkeypatch.setattr(business_database, "close_business_pool", close_pool)

    assert jobs.main([*_ARGS, "--apply"]) == code
    db.close.assert_called_once()
    create.assert_called_once()
    assert create.call_args.args == (f"https://{REF}.supabase.co", "synthetic-role-key")
    dsn = conninfo_to_dict(build.call_args.kwargs["database_url"])
    assert dsn["sslmode"] == "verify-full"
    assert dsn["port"] == "5432"
    assert dsn["user"] == f"postgres.{REF}"
    assert dsn["host"] == "ops-fixture.pooler.supabase.com"
    assert dsn["password"] == "fixture-password:6543@tag"
    assert dsn["dbname"] == "postgres"
    assert "root.pem" in dsn["sslrootcert"]
    assert build.call_args.kwargs["supabase_client"] is client
    service.resume_pending.assert_called_once_with(limit=7)
    close_pool.assert_called_once()
    log = capsys.readouterr()
    assert "synthetic-role-key" not in log.out + log.err
    assert "fixture-password" not in log.out + log.err
    assert json.loads(log.out.splitlines()[-1]) == result
