"""The operator-only force-complete entry point (Lane 6)."""

from __future__ import annotations

import json
from contextlib import nullcontext
from unittest.mock import MagicMock

import pytest
from argus.domain.account_deletion.service import (
    AccountDeletionIncomplete,
    AccountDeletionRejected,
    DeletionOutcome,
)

from scripts.ops import render_operator_job as jobs
from tests.test_apply_approved_migrations import SHA
from tests.test_render_maintenance_jobs import render_env  # noqa: F401

USER = "00000000-0000-4000-8000-000000000001"
ARGS = [
    "--build-sha",
    SHA,
    "force-account-deletion-step",
    "--user-id",
    USER,
    "--step",
    "apple",
    "--operator",
    "lucas",
]


@pytest.fixture
def service(monkeypatch):  # noqa: ANN001, ANN201
    built = MagicMock()
    monkeypatch.setattr(jobs, "_open_job_db", lambda *_: nullcontext(MagicMock()))
    monkeypatch.setattr(jobs, "_deletion_service", lambda *_: nullcontext(built))
    return built


PLAN = {"step": "apple", "pending_days": 8, "last_error": "invalid_request"}


def _last(capsys) -> dict:  # noqa: ANN001
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def test_check_only_uses_the_read_only_plan_and_never_builds_the_write_service(
    monkeypatch, capsys
) -> None:
    db = MagicMock()
    db.transaction.return_value = nullcontext()
    db.execute.return_value.fetchone.return_value = (
        "data_deleted",
        {
            "pending_since": {"apple": "2026-01-01T12:00:00+00:00"},
            "last_error": {"apple": "invalid_request"},
        },
    )
    monkeypatch.setattr(jobs, "_open_job_db", lambda *_: nullcontext(db))
    monkeypatch.setattr(
        jobs, "_deletion_service", lambda *_: pytest.fail("write service")
    )

    assert (
        jobs.main([*ARGS, "--check-only", "--reason", "synthetic provider unavailable"])
        == 0
    )
    assert db.execute.call_args_list[0].args == ("SET TRANSACTION READ ONLY",)
    assert len(db.execute.call_args_list) == 2
    plan = _last(capsys)
    assert plan["dry_run"] is True and plan["forced"] is False
    assert plan["step"] == "apple"
    assert plan["last_error"] == "invalid_request"


def test_confirm_forces_the_step_then_resumes_the_run(service, capsys) -> None:  # noqa: ANN001
    service.force_complete_step.return_value = {
        **PLAN,
        "dry_run": False,
        "revoke_attempt": "invalid_request",
        "forced": True,
    }
    service.delete_account.return_value = DeletionOutcome(status="done", counts={})
    args = [*ARGS, "--reason", "Apple invalid_request for 7 days", "--confirm"]
    assert jobs.main(args) == 0
    assert service.force_complete_step.call_args.kwargs["confirm"] is True
    service.delete_account.assert_called_once_with(user_id=USER, origin="force")
    assert _last(capsys) == {"forced": True, "status": "done"}


def test_a_revoke_that_now_succeeds_is_not_forced(service, capsys) -> None:  # noqa: ANN001
    service.force_complete_step.return_value = {
        **PLAN,
        "dry_run": False,
        "revoke_attempt": "completed",
        "forced": False,
    }
    service.delete_account.return_value = DeletionOutcome(status="done", counts={})
    assert jobs.main([*ARGS, "--reason", "app removed", "--confirm"]) == 0
    assert _last(capsys) == {"forced": False, "status": "done"}


def test_a_step_pending_under_7_days_is_refused(service, capsys) -> None:  # noqa: ANN001
    service.force_complete_step.side_effect = AccountDeletionRejected(
        "step_pending_under_7_days"
    )
    assert jobs.main([*ARGS, "--reason", "app removed", "--confirm"]) == 1
    service.delete_account.assert_not_called()
    assert _last(capsys) == {"forced": False, "reason": "step_pending_under_7_days"}


def test_still_pending_elsewhere_is_reported(service, capsys) -> None:  # noqa: ANN001
    service.force_complete_step.return_value = {**PLAN, "forced": True}
    service.delete_account.side_effect = AccountDeletionIncomplete(
        "third_party_pending", ["plaid"]
    )
    assert jobs.main([*ARGS, "--reason", "app removed", "--confirm"]) == 0
    assert _last(capsys)["pending"] == ["plaid"]


def test_refuses_an_email_in_the_reason_and_unknown_steps(service) -> None:  # noqa: ANN001
    with pytest.raises(SystemExit) as exited:
        jobs.main([*ARGS, "--reason", "asked by someone@example.com", "--confirm"])
    assert exited.value.code == 2
    with pytest.raises(SystemExit):
        jobs.main(
            [
                *ARGS[:3],
                "--user-id",
                USER,
                "--step",
                "storage",
                "--operator",
                "x",
                "--reason",
                "y",
                "--confirm",
            ]
        )
    service.force_complete_step.assert_not_called()


def test_no_run_waiting_is_a_failure(service, capsys) -> None:  # noqa: ANN001
    service.force_complete_step.side_effect = AccountDeletionRejected(
        "no_run_awaiting_third_parties"
    )
    assert jobs.main([*ARGS, "--reason", "app removed", "--confirm"]) == 1
    service.delete_account.assert_not_called()


@pytest.mark.parametrize("mode", ["--confirm", "--check-only"])
def test_refused_missing_service_role_never_connects(monkeypatch, capsys, mode) -> None:
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY")
    monkeypatch.setattr(jobs, "_open_job_db", lambda *_: pytest.fail("connected"))
    assert jobs.main([*ARGS, "--reason", "synthetic provider unavailable", mode]) == 2
    assert "SUPABASE_SERVICE_ROLE_KEY" in capsys.readouterr().err
