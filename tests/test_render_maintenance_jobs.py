"""Only the shared Render entry point can run operator maintenance."""

from __future__ import annotations

from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock

import psycopg
import pytest

from scripts.ops import render_operator_job as jobs
from tests.test_apply_approved_migrations import POOLER, REF, SHA

_DB = f"postgresql://postgres.{REF}:fixture-password%3A6543%40tag@{POOLER}:5432/postgres"
_CA = "CUADRAO_MIGRATION_SSL_ROOT_CERT_PEM"
_FORCE_ARGS = [
    "--user-id",
    "00000000-0000-4000-8000-000000000001",
    "--step",
    "apple",
    "--reason",
    "synthetic provider unavailable",
    "--operator",
    "fixture",
]


@pytest.fixture(autouse=True)
def render_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.setenv("RENDER_GIT_COMMIT", SHA)
    monkeypatch.setenv("DATABASE_URL", _DB)
    monkeypatch.setenv("SUPABASE_URL", f"https://{REF}.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "synthetic-role-key")
    monkeypatch.setenv(_CA, "synthetic CA")
    for name in ("PGHOSTADDR", "PGSERVICE", "PGSERVICEFILE", "PGPASSFILE", "PGOPTIONS"):
        monkeypatch.delenv(name, raising=False)


_MAINTENANCE_COMMANDS = [
    ["resume-account-deletions", "--apply"],
    ["rebuild-business-search-index", "--apply", "--all"],
    ["force-account-deletion-step", "--confirm", *_FORCE_ARGS],
]


@pytest.mark.parametrize("command", _MAINTENANCE_COMMANDS)
@pytest.mark.parametrize("port", [5432, 6543])
def test_maintenance_connects_in_session_mode_without_printing_the_url(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    command: list[str],
    port: int,
) -> None:
    raw = _DB.replace(":5432/", f":{port}/")
    monkeypatch.setenv("DATABASE_URL", raw)
    connect = Mock(side_effect=psycopg.OperationalError(_DB))
    monkeypatch.setattr(psycopg, "connect", connect)

    assert jobs.main(["--build-sha", SHA, *command]) == 2
    connect.assert_called_once()
    assert connect.call_args.args == (_DB,)
    assert connect.call_args.kwargs["sslmode"] == "verify-full"
    log = capsys.readouterr()
    assert "OperationalError" in log.err
    assert "fixture-password" not in log.err + log.out


@pytest.mark.parametrize("command", _MAINTENANCE_COMMANDS)
@pytest.mark.parametrize(
    ("name", "value", "reason"),
    [
        ("RENDER", "false", "requires a Render build"),
        ("RENDER_GIT_COMMIT", "b" * 40, "build SHA"),
        ("DATABASE_URL", _DB.replace(POOLER, "wrong.example"), "session pooler"),
        ("DATABASE_URL", _DB.replace(REF, "z" * 20), "project ref"),
        ("DATABASE_URL", _DB.replace(":5432/", ":6432/"), "port 5432"),
        ("DATABASE_URL", _DB + "?sslmode=disable", "query or fragment"),
        (_CA, "", _CA),
    ],
)
def test_maintenance_refuses_unverified_builds_and_targets_before_connect(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    command: list[str],
    name: str,
    value: str,
    reason: str,
) -> None:
    monkeypatch.setenv(name, value)
    monkeypatch.setattr(psycopg, "connect", lambda *_a, **_k: pytest.fail("connected"))

    assert jobs.main(["--build-sha", SHA, *command]) == 2
    log = capsys.readouterr()
    assert reason in log.err
    assert "fixture-password" not in log.err + log.out


def test_force_needs_its_own_flag_and_an_account_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(psycopg, "connect", lambda *_a, **_k: pytest.fail("connected"))
    for flags in (
        _FORCE_ARGS,
        _FORCE_ARGS + ["--apply"],
        ["--confirm", *_FORCE_ARGS[2:]],
    ):
        with pytest.raises(SystemExit) as caught:
            jobs.main(["--build-sha", SHA, "force-account-deletion-step", *flags])
        assert caught.value.code == 2


def test_search_default_checks_without_writes(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from argus.domain.business import search_index

    db = Mock()
    db.transaction.return_value = nullcontext()
    monkeypatch.setattr(jobs, "_open_job_db", lambda *_: nullcontext(db), raising=False)
    drift = Mock(return_value=3)
    apply = Mock(side_effect=AssertionError("wrote to the index"))
    monkeypatch.setattr(search_index, "drift", drift)
    monkeypatch.setattr(search_index, "rebuild", apply)

    assert jobs.main(["--build-sha", SHA, "rebuild-business-search-index", "--all"]) == 1
    db.execute.assert_any_call("SET TRANSACTION READ ONLY")
    drift.assert_called_once_with(db, None)
    apply.assert_not_called()
    assert "differing_rows=3" in capsys.readouterr().out


def test_maintenance_requires_verify_full_and_cleans_up_certificate(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    certs: list[Path] = []

    def refuse(dsn: str, *, sslmode: str, sslrootcert: str, **_kwargs: object) -> None:
        assert dsn == _DB
        assert sslmode == "verify-full"
        cert = Path(sslrootcert)
        assert cert.read_text() == "synthetic CA"
        assert cert.stat().st_mode & 0o777 == 0o600
        certs.append(cert)
        raise psycopg.OperationalError(dsn)

    monkeypatch.setattr(psycopg, "connect", refuse)
    assert jobs.main(["--build-sha", SHA, "resume-account-deletions"]) == 2
    assert len(certs) == 1 and not certs[0].exists()
    assert "fixture-password" not in capsys.readouterr().err


def test_search_has_no_laptop_connection_selector(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(jobs, "_open_job_db", lambda *_: pytest.fail("connected"))
    with pytest.raises(SystemExit) as error:
        jobs.main(
            [
                "--build-sha",
                SHA,
                "rebuild-business-search-index",
                "--all",
                "--database-url-env",
                "synthetic-env-selector",
            ]
        )
    assert error.value.code == 2


@pytest.mark.parametrize(
    "module",
    [
        "resume_account_deletions",
        "force_account_deletion_step",
        "rebuild_business_search_index",
    ],
)
def test_direct_laptop_cli_is_retired(module: str) -> None:
    import subprocess
    import sys

    result = subprocess.run(
        [sys.executable, "-m", f"scripts.ops.{module}"],
        text=True,
        capture_output=True,
        check=False,
        timeout=10,
    )
    assert result.returncode == 2
    assert "Render operator job" in result.stderr
