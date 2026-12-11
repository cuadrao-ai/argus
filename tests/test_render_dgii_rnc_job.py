"""The registry uses the existing Render job entry point, never a laptop loader."""

from __future__ import annotations

from pathlib import Path

import psycopg
import pytest

from scripts.ops import render_operator_job as jobs
from tests.test_apply_approved_migrations import POOLER, REF, SHA

_DSN = f"postgresql://postgres.{REF}:fixture-password%3A6543%40tag@{POOLER}:5432/postgres"
_CA_VAR = "CUADRAO_MIGRATION_SSL_ROOT_CERT_PEM"
_ARGS = ["--build-sha", SHA, "refresh-dgii-registry"]


@pytest.fixture(autouse=True)
def render_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("PGHOSTADDR", "PGSERVICE", "PGSERVICEFILE", "PGPASSFILE", "PGOPTIONS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.setenv("RENDER_GIT_COMMIT", SHA)
    monkeypatch.setenv("SUPABASE_URL", f"https://{REF}.supabase.co")
    monkeypatch.setenv("DATABASE_URL", _DSN)
    monkeypatch.setenv(_CA_VAR, "synthetic CA")


@pytest.mark.parametrize(
    ("name", "value", "reason"),
    [
        ("RENDER", "false", "requires a Render build"),
        ("RENDER_GIT_COMMIT", "b" * 40, "build SHA"),
        ("DATABASE_URL", "", "DATABASE_URL is not set"),
        ("DATABASE_URL", _DSN.replace(POOLER, "local.example"), "session pooler"),
        ("DATABASE_URL", _DSN.replace(":5432/", ":6432/"), "port 5432"),
        ("DATABASE_URL", _DSN.replace(REF, "z" * 20), "project ref"),
        ("DATABASE_URL", _DSN + "?sslmode=disable", "query or fragment"),
        ("PGHOSTADDR", "127.0.0.1", "could redirect"),
        ("PGOPTIONS", "-c search_path=fixture", "could redirect"),
        (_CA_VAR, "", _CA_VAR),
    ],
)
def test_registry_refuses_bad_targets_before_download_or_connect(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    name: str,
    value: str,
    reason: str,
) -> None:
    monkeypatch.setenv(name, value)
    monkeypatch.setattr(psycopg, "connect", lambda *_a, **_k: pytest.fail("connected"))
    monkeypatch.setattr(
        jobs, "_download_registry", lambda *_: pytest.fail("downloaded"), raising=False
    )

    assert jobs.main([*_ARGS, "--check-only"]) == 2
    assert reason in capsys.readouterr().err


@pytest.mark.parametrize("port", [5432, 6543])
def test_registry_connects_with_the_service_ca_and_no_secret_in_errors(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], port: int
) -> None:
    monkeypatch.setenv("DATABASE_URL", _DSN.replace(":5432/", f":{port}/"))
    certs: list[Path] = []

    def refuse(dsn: str, *, sslmode: str, sslrootcert: str, **options: object) -> None:
        assert sslmode == "verify-full"
        assert dsn == _DSN
        cert = Path(sslrootcert)
        assert cert.read_text() == "synthetic CA"
        assert cert.stat().st_mode & 0o777 == 0o600
        certs.append(cert)
        raise psycopg.OperationalError(dsn)

    monkeypatch.setattr(jobs, "_download_registry", lambda *_: None, raising=False)
    monkeypatch.setattr(psycopg, "connect", refuse)

    assert jobs.main(_ARGS) == 2
    captured = capsys.readouterr()
    assert "OperationalError" in captured.err
    assert "fixture-password" not in captured.out + captured.err
    assert len(certs) == 1 and not certs[0].exists()


def test_registry_cannot_take_a_target_or_an_ambiguous_apply(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(jobs, "_download_registry", lambda *_: pytest.fail("downloaded"))
    for flags in (["--target", "staging"], ["--check-only", "--apply"], ["--app"]):
        with pytest.raises(SystemExit) as error:
            jobs.main([*_ARGS, *flags])
        assert error.value.code == 2
