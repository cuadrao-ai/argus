"""The DGII load runs session SQL, so it refuses the transaction pooler."""

from __future__ import annotations

from dataclasses import replace

import pytest

from scripts.ops.dgii_rnc_import import LOAD, RncImportError, _apply_load
from tests.test_dgii_rnc_import import _Completed, _one_row


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://postgres.ref:secret@aws-1-us-east-2.pooler.supabase.com:6543/postgres",
        "postgresql://user:secret@db/postgres?port=6543",
        "host=db port=6543 dbname=postgres user=user password=secret",
    ],
)
def test_the_load_refuses_the_transaction_pooler_before_any_statement(
    monkeypatch, capsys, url: str
) -> None:
    def fake_run(*_args, **_kwargs):
        raise AssertionError("psql must not run")

    monkeypatch.setattr("scripts.ops.dgii_rnc_import.subprocess.run", fake_run)
    monkeypatch.setattr("scripts.ops.dgii_rnc_import.subprocess.Popen", fake_run)
    with pytest.raises(RncImportError, match="6543") as caught:
        _apply_load(url, _one_row(), LOAD)
    assert "secret" not in str(caught.value)
    assert capsys.readouterr().out == ""


def test_the_load_refuses_a_transaction_pooler_port_from_the_environment(
    monkeypatch,
) -> None:
    monkeypatch.setenv("PGPORT", "6543")
    monkeypatch.setattr(
        "scripts.ops.dgii_rnc_import.subprocess.run",
        lambda *_args, **_kwargs: pytest.fail("psql must not run"),
    )
    with pytest.raises(RncImportError, match="6543"):
        _apply_load("postgres://user:secret@db/postgres", _one_row(), LOAD)


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://postgres.ref:secret@aws-1-us-east-2.pooler.supabase.com:5432/postgres",
        "postgres://user:secret@db/postgres",
    ],
)
def test_the_load_runs_on_a_session_connection(monkeypatch, url: str) -> None:
    monkeypatch.delenv("PGPORT", raising=False)
    seen: list[list[str]] = []

    def fake_run(args, *, input, text, capture_output, check):
        seen.append(args)
        return _Completed(stdout="1000\n0\n0\n")

    monkeypatch.setattr("scripts.ops.dgii_rnc_import.subprocess.run", fake_run)
    with pytest.raises(RncImportError):
        _apply_load(url, _one_row(), replace(LOAD, size_limit_bytes=1))
    assert [args[-1] for args in seen] == [url]
