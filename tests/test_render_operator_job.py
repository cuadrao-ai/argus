"""Prove the approval, target and apply checks through the job entry point."""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psycopg
import pytest
import yaml

from scripts.ops import apply_approved_migrations as applier
from scripts.ops import render_operator_job as jobs
from tests.test_apply_approved_migrations import (
    DIRECT,
    POOLER,
    REF,
    SHA,
    _Cursor,
    _git,
    _record,
    _Server,
)

_VERSION = "20261210193000"
_APPROVAL = "docs/release-manifests/approval.json"
_VERSIONS = "docs/release-manifests/versions.json"
_SQL = "create table example_migration (id integer);"
_CA = "synthetic-CA"
_REMOVED_LOGIN_VAR = "CUADRAO_MIGRATION_" + "DATABASE_URL"
_DSN = f"postgresql://postgres.{REF}:fixture-password%3A6543%40tag@{POOLER}:5432/postgres"


def _head(repo: Path) -> str:
    return subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=repo, text=True
    ).strip()


@pytest.fixture
def job(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, list[str]]:
    repo = tmp_path / "source"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", jobs.APPROVAL_BRANCH)
    migration = repo / f"supabase/migrations/{_VERSION}_example.sql"
    migration.parent.mkdir(parents=True)
    migration.write_text(_SQL)
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "candidate")
    candidate = _head(repo)
    (repo / _APPROVAL).parent.mkdir(parents=True)
    now = datetime.now(timezone.utc)
    (repo / _APPROVAL).write_text(
        _record(
            candidate_sha=candidate,
            versions_sha256=applier.versions_digest([_VERSION]),
            issued_at=(now - timedelta(minutes=1)).isoformat(),
            expires_at=(now + timedelta(days=1)).isoformat(),
        )
    )
    (repo / _VERSIONS).write_text(json.dumps([_VERSION]))
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "approval")
    approval = _head(repo)
    # A newer build changes the SQL. The job must still read the exact candidate.
    migration.write_text("create table changed_migration (id integer);")
    _git(repo, "commit", "-qam", "later change")
    monkeypatch.setattr(jobs, "APPROVAL_REPO", str(repo))
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.setenv("RENDER_GIT_COMMIT", SHA)
    monkeypatch.setenv("SUPABASE_URL", f"https://{REF}.supabase.co")
    monkeypatch.delenv(_REMOVED_LOGIN_VAR, raising=False)
    monkeypatch.setenv("DATABASE_URL", _DSN)
    monkeypatch.setenv("CUADRAO_MIGRATION_SSL_ROOT_CERT_PEM", _CA)
    return repo, [
        "--build-sha", SHA, "apply-approved-migrations",
        "--approval-sha", approval, "--hosted-approval", _APPROVAL,
        "--candidate-sha", candidate, "--approved-file", _VERSIONS,
        "--allow-host", POOLER, "--allow-database", "postgres",
    ]  # fmt: skip


class _HostedServer(_Server):
    def __init__(
        self, *, lock_free: bool = True, ledger: list[str] | None = None
    ) -> None:
        super().__init__(ledger or [], lock_free=lock_free)
        self.info.host = POOLER
        self.info.port = 5432
        self.info.user = f"postgres.{REF}"
        self.writes: list[tuple[str, object]] = []

    def execute(self, sql: str, params: object = None) -> _Cursor:
        if "current_database()" in sql:
            self.statements.append(sql)
            return _Cursor([("postgres",)])
        if "create table" in sql or sql.startswith("insert into"):
            self.writes.append((sql, params))
        return super().execute(sql, params)


@pytest.mark.parametrize("port", [5432, 6543])
@pytest.mark.parametrize("execute", [False, True], ids=["check-only", "apply"])
def test_job_runs_one_checked_plan_with_the_service_database_url(
    job: tuple[Path, list[str]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    execute: bool,
    port: int,
) -> None:
    _, argv = job
    monkeypatch.setenv("DATABASE_URL", _DSN.replace(":5432/", f":{port}/"))
    server = _HostedServer()
    cert_paths: list[Path] = []

    def connect(dsn: str, **kwargs: object) -> _HostedServer:
        assert dsn == _DSN
        assert kwargs["sslmode"] == "verify-full"
        assert kwargs["autocommit"] is True
        ca = Path(str(kwargs["sslrootcert"]))
        assert ca.read_text() == _CA
        cert_paths.append(ca)
        return server

    monkeypatch.setattr(psycopg, "connect", connect)
    mode = (
        ["--execute", "--hosted-confirm", "apply-2026-10-20"]
        if execute
        else ["--check-only"]
    )
    assert jobs.main([*argv, *mode]) == 0
    output = capsys.readouterr()
    log = output.out
    assert "fixture-password" not in output.out + output.err
    assert f"RECORD    {_VERSION} example" in log
    assert (
        "applied 1 step(s)" if execute else "dry run: 1 step(s); nothing applied"
    ) in log
    assert [
        next(text for text in server.statements if name in text)
        for name in (
            "current_database()",
            "pg_try_advisory_lock",
            "to_regclass",
            "has_table_privilege",
            "schema_migrations order by",
        )
    ] == server.statements[:5]
    if execute:
        assert server.writes[0] == (_SQL.rstrip(";"), None)
        assert server.writes[1][1] == (_VERSION, [_SQL.rstrip(";")], "example")
    else:
        assert not server.writes
    assert len(cert_paths) == 1 and not cert_paths[0].exists()


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ("remove approval", "hosted-approval"),
        ("uncommitted approval", "not tracked"),
        ("bad build", "build SHA"),
        ("off branch approval", "git merge-base"),
        ("wrong project URL", "project ref"),
        ("retired login only", "refused: DATABASE_URL is not set"),
        ("wrong service project", "service's project"),
        ("query string", "query or fragment"),
        ("wrong port", "port 5432"),
        ("direct connection", "DATABASE_URL must use the session pooler"),
        ("different list", "different list of versions"),
        ("no confirmation", "hosted-confirm"),
        ("use laptop flag", "unrecognized arguments"),
    ],
)
def test_job_refuses_before_opening_database(
    job: tuple[Path, list[str]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    change: str,
    error: str,
) -> None:
    repo, argv = job
    mode = ["--check-only"]
    if change == "remove approval":
        start = argv.index("--hosted-approval")
        del argv[start : start + 2]
    elif change == "uncommitted approval":
        (repo / "docs/release-manifests/untracked.json").write_text(
            (repo / _APPROVAL).read_text()
        )
        argv[argv.index(_APPROVAL)] = "docs/release-manifests/untracked.json"
    elif change == "off branch approval":
        _git(repo, "switch", "-qc", "unmerged")
        _git(repo, "commit", "-q", "--allow-empty", "-m", "unmerged approval")
        argv[argv.index("--approval-sha") + 1] = _head(repo)
    elif change == "bad build":
        monkeypatch.setenv("RENDER_GIT_COMMIT", "b" * 40)
    elif change == "wrong project URL":
        monkeypatch.setenv("DATABASE_URL", _DSN.replace(REF, "z" * 20))
    elif change == "retired login only":
        monkeypatch.delenv("DATABASE_URL")
        monkeypatch.setenv(_REMOVED_LOGIN_VAR, _DSN)
    elif change == "wrong service project":
        monkeypatch.setenv("SUPABASE_URL", f"https://{'z' * 20}.supabase.co")
        monkeypatch.setenv("DATABASE_URL", _DSN.replace(REF, "z" * 20))
    elif change == "wrong port":
        monkeypatch.setenv("DATABASE_URL", _DSN.replace(":5432/", ":6432/"))
    elif change == "query string":
        monkeypatch.setenv("DATABASE_URL", _DSN + "?sslmode=disable")
    elif change == "direct connection":
        monkeypatch.setenv(
            "DATABASE_URL",
            f"postgresql://postgres:fixture-password@{DIRECT}:5432/postgres",
        )
        argv[argv.index("--allow-host") + 1] = DIRECT
    elif change == "different list":
        (repo / _VERSIONS).write_text("[]")
        _git(repo, "commit", "-qam", "different versions")
        argv[argv.index("--approval-sha") + 1] = _head(repo)
    elif change == "no confirmation":
        mode = ["--execute"]
    elif change == "use laptop flag":
        mode += ["--database-url-env", "DATABASE_URL"]

    monkeypatch.setattr(psycopg, "connect", lambda *_a, **_k: pytest.fail("connected"))
    try:
        result = jobs.main([*argv, *mode])
    except SystemExit as exc:
        result = exc.code
    assert result == 2
    stderr = capsys.readouterr().err
    assert error in stderr
    assert "fixture-password" not in stderr


@pytest.mark.parametrize(
    ("lock_free", "ledger", "error"),
    [
        (False, [], "holds the migration lock"),
        (True, [_VERSION], "already in the ledger"),
    ],
)
def test_check_only_refuses_on_the_same_lock_and_ledger_checks(
    job: tuple[Path, list[str]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    lock_free: bool,
    ledger: list[str],
    error: str,
) -> None:
    _, argv = job
    server = _HostedServer(lock_free=lock_free, ledger=ledger)
    monkeypatch.setattr(psycopg, "connect", lambda *_a, **_k: server)
    assert jobs.main([*argv, "--check-only"]) == 2
    assert error in capsys.readouterr().err
    assert not server.writes


def test_job_does_not_log_a_database_error_with_sensitive_input(
    job: tuple[Path, list[str]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _, argv = job
    server = _HostedServer()
    execute = server.execute

    def fail(sql: str, params: object = None) -> _Cursor:
        if sql == _SQL.rstrip(";"):
            raise psycopg.errors.SyntaxError(f"sample private statement: {_DSN}")
        return execute(sql, params)

    monkeypatch.setattr(server, "execute", fail)
    monkeypatch.setattr(psycopg, "connect", lambda *_a, **_k: server)
    assert jobs.main([*argv, "--execute", "--hosted-confirm", "apply-2026-10-20"]) == 2
    stderr = capsys.readouterr().err
    assert "SyntaxError" in stderr
    assert "fixture-password" not in stderr and "sample private statement" not in stderr


def test_job_settings_are_manual_and_only_on_the_api_services() -> None:
    root = Path(__file__).resolve().parents[1]
    names = {
        name
        for settings in (jobs.OperatorSettings, jobs.LedgerSettings)
        for name in settings.model_fields
        if name.startswith("CUADRAO_")
    }
    blueprint = yaml.safe_load((root / "render.yaml").read_text())
    for service in blueprint["services"]:
        declared = {
            entry["key"]: entry for entry in service["envVars"] if entry["key"] in names
        }
        expected = (
            names if service["name"] in {"cuadrao-api", "cuadrao-api-staging"} else set()
        )
        assert set(declared) == expected
        assert all(
            entry == {"key": name, "sync": False} for name, entry in declared.items()
        )
    manifest = json.loads((root / "scripts/ops/staging_env_manifest.json").read_text())
    for service, data in manifest["services"].items():
        declared = {
            entry["name"]: entry for entry in data["entries"] if entry["name"] in names
        }
        assert set(declared) == (names if service == "api" else set())
        for entry in declared.values():
            assert (entry["kind"], entry["keep_current"], entry["optional"]) == (
                "secret",
                True,
                True,
            )
            assert entry["production"]["optional"] is True
            assert "enter" in entry["production"]
            assert not {"value", "local", "copy_from"} & entry.keys()
