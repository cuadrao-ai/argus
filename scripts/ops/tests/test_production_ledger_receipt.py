from __future__ import annotations

import base64
import json
import zlib
from datetime import datetime, timedelta
from importlib import import_module
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pydantic import SecretStr

from scripts.ops import apply_approved_migrations as applier
from scripts.ops import production_migration_gate as gate
from scripts.ops import render_operator_job as operator
from scripts.ops import settings_drift

MANIFEST = Path(operator.__file__).with_name("staging_env_manifest.json")


def keys() -> tuple[str, str]:
    private = Ed25519PrivateKey.generate()
    return (
        base64.b64encode(private.private_bytes_raw()).decode(),
        base64.b64encode(
            private.public_key().public_bytes(
                serialization.Encoding.Raw, serialization.PublicFormat.Raw
            )
        ).decode(),
    )


def challenge(protocol):
    return protocol.Challenge(
        repository="cuadrao-ai/argus",
        pull_request=32,
        mode="promotion",
        target="production",
        service_id="srv-fixtureproduction0",
        candidate_sha="a" * 40,
        workflow_sha="b" * 40,
        build_sha="c" * 40,
        project_ref="d" * 20,
        nonce="e" * 64,
        issued_at=1_000,
    )


@pytest.mark.parametrize(
    "defect",
    [
        "wrong_key",
        "stale",
        "wrong_sha",
        "wrong_build",
        "wrong_nonce",
        "staging",
        "tampered",
        "missing",
        "oversized",
        "duplicate",
    ],
)
def test_missing_or_unbound_ledger_evidence_does_not_verify(defect):
    protocol = import_module("scripts.ops.production_ledger_receipt")
    expected = challenge(protocol)
    signed = expected
    key, verifier = keys()
    now = 1_025
    service = "srv-fixtureproduction0"
    rows = [
        gate.AppliedMigration("20261110000000", "add_marker", ("select 1",)).snapshot()
    ]
    if defect == "wrong_key":
        _, verifier = keys()
    if defect == "wrong_sha":
        signed = signed.model_copy(update={"candidate_sha": "f" * 40})
    if defect == "wrong_build":
        signed = signed.model_copy(update={"build_sha": "f" * 40})
    if defect == "wrong_nonce":
        signed = signed.model_copy(update={"nonce": "f" * 64})
    if defect == "staging":
        service = "srv-fixturestage0"
    if defect == "stale":
        now = expected.issued_at + protocol.CHALLENGE_TTL + 1
    if defect == "duplicate":
        rows *= 2
    with pytest.raises(gate.MigrationGateError):
        token = protocol.sign_receipt(signed, service, rows, key, read_at=1_015)
        if defect == "tampered":
            token = ("A" if token[0] != "A" else "B") + token[1:]
        if defect == "missing":
            token = ""
        if defect == "oversized":
            token = "A" * 66_000
        protocol.verify_receipt(token, expected, verifier, now=now)


@pytest.mark.parametrize(
    ("version", "name", "statements", "status"),
    [
        ("20261110000000", "marker", ("select 1", "select 2"), "pass"),
        ("20261110000000", "marker", ("  select 1;\nselect 2; ",), "pass"),
        ("20261110000000", "marker", ("select 1",), "blocked"),
        ("20261110000000", "marker", None, "blocked"),
        ("20261110000000", "marker", (), "blocked"),
        ("20261110000000", "different", ("select 1", "select 2"), "blocked"),
        ("20261111000000", "marker", ("select 1", "select 2"), "blocked"),
        ("20260710000000", "historical", ("select 3",), "blocked"),
    ],
)
def test_signed_summary_produces_same_report_without_sql(
    version, name, statements, status
):
    protocol = import_module("scripts.ops.production_ledger_receipt")
    expected = challenge(protocol)
    key, verifier = keys()
    raw = gate.AppliedMigration(version, name, statements)
    token = protocol.sign_receipt(
        expected, expected.service_id, [raw.snapshot()], key, read_at=1_015
    )
    rows = protocol.verify_receipt(token, expected, verifier, now=1_025)
    encoded_payload = token.split(".")[0]
    payload = base64.urlsafe_b64decode(encoded_payload + "===")
    assert payload.startswith(protocol._PACKED_PREFIX)
    assert b"select " not in zlib.decompress(payload[len(protocol._PACKED_PREFIX) :])
    params = {
        "candidate_sha": expected.candidate_sha,
        "target": gate.ProductionDatabaseTarget(expected.project_ref, "verified"),
        "candidate_migrations": [
            gate.CandidateMigration.from_source(
                "supabase/migrations/20261110000000_marker.sql", "select 1;\nselect 2;"
            )
        ],
    }
    before = gate.build_migration_report(**params, applied_migrations=[raw])
    after = gate.build_migration_report(**params, applied_migrations=rows)
    assert before == after
    assert after["status"] == status


@pytest.fixture(scope="module")
def repository_migrations() -> list[gate.CandidateMigration]:
    supabase = Path(__file__).resolve().parents[3] / "supabase"
    paths = [
        *sorted((supabase / "migrations_archive").glob("*.sql")),
        *sorted((supabase / "migrations").glob("*.sql")),
    ]
    return [
        gate.CandidateMigration.from_source(
            f"supabase/migrations/{path.name}", path.read_bytes().decode("utf-8")
        )
        for path in paths
    ]


def _verify_round_trip(protocol, rows):
    expected = challenge(protocol)
    private, public = keys()
    token = protocol.sign_receipt(
        expected, expected.service_id, rows, private, read_at=1_015
    )
    return token, protocol.verify_receipt(token, expected, public, now=1_025)


#: The ledger length that a receipt must always have room for. The repository
#: itself is the other case, so the test also fails if it outgrows this number.
GROWN_LEDGER_ROWS = 711


@pytest.mark.parametrize("grown_rows", [0, GROWN_LEDGER_ROWS])
def test_signed_receipt_fits_real_and_grown_ledger(repository_migrations, grown_rows):
    protocol = import_module("scripts.ops.production_ledger_receipt")
    history = [
        gate.AppliedMigration(row.version, row.name, row.statements)
        for row in repository_migrations
    ]
    assert len(history) >= 237
    assert len(history) < GROWN_LEDGER_ROWS
    for i in range(grown_rows - len(repository_migrations)):
        migration = repository_migrations[i % len(repository_migrations)]
        version = (datetime(2091, 1, 1) + timedelta(seconds=i)).strftime("%Y%m%d%H%M%S")
        history.append(
            gate.AppliedMigration(
                version,
                f"{migration.name}_grown_{i}",
                tuple(
                    f"{statement}\n-- receipt fixture {version}"
                    for statement in migration.statements
                ),
            )
        )
    rows = [migration.snapshot() for migration in history]
    assert len(rows) == max(grown_rows, len(repository_migrations))
    token, verified = _verify_round_trip(protocol, list(reversed(rows)))
    assert len(token) < protocol.MAX_RECEIPT * 0.85
    assert verified == sorted(rows, key=lambda row: row.version)


@pytest.mark.parametrize(
    ("scenario", "stop_reasons"),
    [
        ("reset", []),
        ("reconciled", []),
        ("historical_drift", ["historical_production_ledger_drift"]),
        ("unknown_extra", ["unexpected_applied_migrations"]),
    ],
)
def test_signed_receipt_keeps_gate_report_with_pinned_fingerprints(
    repository_migrations, scenario, stop_reasons
):
    protocol = import_module("scripts.ops.production_ledger_receipt")
    reconciliation = gate._LEDGER_RECONCILIATION_THROUGH
    if scenario in {"reconciled", "historical_drift"}:
        candidates = [
            row for row in repository_migrations if row.version <= reconciliation
        ]
        catalog = gate._candidate_catalog_sha256(candidates)
    else:
        candidates = [
            row
            for row in repository_migrations
            if (Path(__file__).resolve().parents[3] / row.path).is_file()
        ]
        catalog = gate._RECONCILED_CANDIDATE_CATALOG_SHA256

    applied = [
        gate.AppliedMigration(row.version, row.name, row.statements) for row in candidates
    ]
    if scenario == "historical_drift":
        last = applied[-1]
        applied[-1] = gate.AppliedMigration(
            last.version, "historical_drift", last.statements
        )
    if scenario == "unknown_extra":
        applied.append(
            gate.AppliedMigration("20990101000000", "unexpected", ("select 1",))
        )

    params = {
        "candidate_sha": "a" * 40,
        "target": gate.ProductionDatabaseTarget("d" * 20, "not_exported"),
        "candidate_migrations": candidates,
        "reconciled_candidate_catalog_sha256": catalog,
        "reconciled_production_ledger_sha256s": gate._RECONCILED_PRODUCTION_LEDGER_SHA256S,
    }
    _, verified = _verify_round_trip(protocol, [row.snapshot() for row in applied])
    before = gate.build_migration_report(**params, applied_migrations=applied)
    after = gate.build_migration_report(**params, applied_migrations=verified)
    assert after == before
    assert after["stop_reasons"] == stop_reasons


def test_receipt_size_refusal_reports_only_count_and_length(monkeypatch):
    protocol = import_module("scripts.ops.production_ledger_receipt")
    expected = challenge(protocol)
    private, _ = keys()
    rows = [
        gate.AppliedMigration("20261110000000", "not_for_logs", ("select 1",)).snapshot()
    ]
    token = protocol.sign_receipt(
        expected, expected.service_id, rows, private, read_at=1_015
    )
    monkeypatch.setattr(protocol, "MAX_RECEIPT", 128)
    with pytest.raises(gate.MigrationGateError) as error:
        protocol.sign_receipt(
            expected, expected.service_id, rows, private, read_at=1_015
        )
    assert str(error.value) == (
        f"ledger receipt exceeds the size limit (rows=1, receipt_length={len(token)})"
    )


def _sign_payload(protocol, payload, private):
    signature = protocol.signing_key(private).sign(payload)
    return f"{protocol._encode(payload)}.{protocol._encode(signature)}"


def test_updated_verifier_reads_legacy_signed_json_receipt():
    protocol = import_module("scripts.ops.production_ledger_receipt")
    expected = challenge(protocol)
    private, public = keys()
    row = gate.AppliedMigration("20261110000000", "marker", ("select 1",)).snapshot()
    payload = json.dumps(
        {
            "schema_id": "cuadrao.migration-ledger.v1",
            "challenge": expected.model_dump(),
            "read_at": 1_015,
            "rows": [row.model_dump()],
        },
        separators=(",", ":"),
    ).encode()
    token = _sign_payload(protocol, payload, private)
    assert protocol.verify_receipt(token, expected, public, now=1_025) == [row]


@pytest.mark.parametrize("defect", ["truncated", "trailing", "oversized_expansion"])
def test_signed_compressed_receipt_checks_expansion_and_stream_end(monkeypatch, defect):
    protocol = import_module("scripts.ops.production_ledger_receipt")
    expected = challenge(protocol)
    private, public = keys()
    token = protocol.sign_receipt(
        expected, expected.service_id, [], private, read_at=1_015
    )
    payload = protocol._decode(token.split(".")[0])
    if defect == "truncated":
        payload = payload[:-1]
    elif defect == "trailing":
        payload += zlib.compress(b"extra stream")
    else:
        monkeypatch.setattr(protocol, "_MAX_DECODED_BYTES", 64)
    token = _sign_payload(protocol, payload, private)
    with pytest.raises(gate.MigrationGateError, match="could not be authenticated"):
        protocol.verify_receipt(token, expected, public, now=1_025)


def test_signature_is_checked_before_receipt_expansion(monkeypatch):
    protocol = import_module("scripts.ops.production_ledger_receipt")
    expected = challenge(protocol)
    private, _ = keys()
    _, wrong_public = keys()
    token = protocol.sign_receipt(
        expected, expected.service_id, [], private, read_at=1_015
    )

    def unexpected_inflate(_):
        pytest.fail("unverified receipt must not be expanded")

    monkeypatch.setattr(protocol, "_inflate", unexpected_inflate)
    with pytest.raises(gate.MigrationGateError, match="could not be authenticated"):
        protocol.verify_receipt(token, expected, wrong_public, now=1_025)


@pytest.mark.parametrize(
    ("user", "port", "host", "suffix", "expected"),
    [
        ("ledger_reader", 6543, "aws-0.pooler.supabase.com", "", 5432),
        ("ledger_reader", 5432, "aws-0.pooler.supabase.com", "", 5432),
        ("ledger_reader", 5433, "aws-0.pooler.supabase.com", "", None),
        ("ledger_reader", 5432, "db.invalid", "", None),
        ("ledger_reader", 5432, "aws-0.pooler.supabase.com", "?options=x", None),
        ("postgres", 5432, "aws-0.pooler.supabase.com", "", None),
    ],
)
def test_read_only_session_url_keeps_the_pooler_checks(
    user, port, host, suffix, expected
):
    ref = "d" * 20
    url = f"postgresql://{user}.{ref}:synthetic@{host}:{port}/postgres{suffix}"
    if expected is None:
        with pytest.raises(applier.ApplyError) as exc:
            operator._session_url(SecretStr(url), ref, ledger_reader=True)
        assert "synthetic" not in str(exc.value)
    else:
        result = operator._session_url(SecretStr(url), ref, ledger_reader=True)
        assert result.get_secret_value() == url.replace(f":{port}/", f":{expected}/")


def test_workflow_no_longer_receives_the_database_credentials():
    from pathlib import Path

    workflow = Path(".github/workflows/production-migration-gate.yml").read_text()
    assert "CUADRAO_PRODUCTION_LEDGER_READ_URL" not in workflow
    assert "CUADRAO_MIGRATION_LEDGER_VERIFY_KEY" in workflow
    assert "statuses: write" in workflow
    import yaml

    data = yaml.safe_load(workflow)
    job = data["jobs"]["production-migration-gate"]
    checkout = next(
        step
        for step in job["steps"]
        if step.get("uses", "").startswith("actions/checkout@")
    )
    assert checkout["with"]["fetch-depth"] == 0
    assert checkout["with"]["persist-credentials"] is False
    assert "pull_request_target:" not in workflow


@pytest.mark.parametrize(
    "target,defect",
    [
        ("production", None),
        ("production", "build"),
        ("production", "project"),
        ("production", "ca"),
        ("production", "pooler"),
        ("production", "privileged"),
        ("production", "size"),
        ("production", "service"),
        ("production", "renamed"),
        ("staging", None),
        ("staging", "service"),
        ("staging", "project"),
    ],
)
def test_render_command_reads_once_or_refuses_before_connecting(
    target, defect, monkeypatch, capsys
):
    protocol = import_module("scripts.ops.production_ledger_receipt")
    api = json.loads(MANIFEST.read_text())["services"]["api"]
    service_ids = {
        "production": settings_drift.production_service_id("api"),
        "staging": api["service_id"],
    }
    dashboard_names = {
        "production": api["production"]["service_name"],
        "staging": api["service_name"],
    }
    other = "staging" if target == "production" else "production"
    expected = challenge(protocol).model_copy(
        update={"service_id": service_ids["production"]}
    )
    if target == "staging":
        expected = expected.model_copy(
            update={
                "target": target,
                "service_id": service_ids["staging"],
                "project_ref": "s" * 20,
            }
        )
    private, public = keys()
    config = {
        "RENDER": "true",
        "RENDER_GIT_COMMIT": expected.build_sha,
        "RENDER_SERVICE_ID": expected.service_id,
        "RENDER_SERVICE_NAME": dashboard_names[target],
        "RENDER_GIT_REPO_SLUG": expected.repository,
        "SUPABASE_URL": f"https://{expected.project_ref}.supabase.co",
        "DATABASE_URL": "must-not-be-read",
        "CUADRAO_PRODUCTION_LEDGER_READ_URL": (
            f"postgresql://ledger_reader.{expected.project_ref}:synthetic"
            "@aws-0.pooler.supabase.com:6543/postgres"
        ),
        "CUADRAO_MIGRATION_SSL_ROOT_CERT_PEM": "fixture certificate",
        "CUADRAO_MIGRATION_LEDGER_SIGNING_KEY": private,
    }
    if defect == "service":
        config["RENDER_SERVICE_ID"] = service_ids[other]
    if defect == "renamed":
        config["RENDER_SERVICE_NAME"] = "slug-from-before-the-rename"
    if defect == "build":
        config["RENDER_GIT_COMMIT"] = "f" * 40
    if defect == "project":
        config["SUPABASE_URL"] = f"https://{'f' * 20}.supabase.co"
    if defect == "ca":
        config["CUADRAO_MIGRATION_SSL_ROOT_CERT_PEM"] = ""
    if defect == "pooler":
        config["CUADRAO_PRODUCTION_LEDGER_READ_URL"] = config[
            "CUADRAO_PRODUCTION_LEDGER_READ_URL"
        ].replace("aws-0.pooler.supabase.com", "fixture.invalid")
    if defect == "privileged":
        config["CUADRAO_PRODUCTION_LEDGER_READ_URL"] = config[
            "CUADRAO_PRODUCTION_LEDGER_READ_URL"
        ].replace("ledger_reader.", "postgres.")
    for name, value in config.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(operator, "time", lambda: 1020)
    if defect == "size":
        monkeypatch.setattr(protocol, "MAX_RECEIPT", 128)
    reads = []

    def read(url, *, ssl_root_cert, connect_factory):
        assert url == config["CUADRAO_PRODUCTION_LEDGER_READ_URL"].replace(
            ":6543", ":5432"
        )
        assert Path(ssl_root_cert).read_text() == "fixture certificate"
        assert connect_factory is operator._connect_job_db
        reads.append(url)
        return [gate.AppliedMigration("20261110000000", "marker", ("select 1",))]

    monkeypatch.setattr(gate, "read_applied_migrations", read)
    code = operator.main(
        [
            "--build-sha",
            expected.build_sha,
            "read-production-migration-ledger",
            "--challenge",
            expected.encode(),
        ]
    )
    captured = capsys.readouterr()
    assert all(
        value not in captured.out + captured.err
        for value in ("synthetic", "must-not-be-read", private, "select 1")
    )
    if defect == "size":
        assert code == 2
        assert len(reads) == 1
        assert captured.out == (
            f"operator job: read-production-migration-ledger; build: {expected.build_sha}\n"
        )
        prefix = "refused: ledger receipt exceeds the size limit (rows=1, receipt_length="
        assert captured.err.startswith(prefix) and captured.err.endswith(")\n")
        assert captured.err.removeprefix(prefix).removesuffix(")\n").isdecimal()
    elif defect and defect != "renamed":
        assert code == 2
        assert reads == []
        assert "Signed ledger receipt" not in captured.out
    else:
        assert code == 0
        assert len(reads) == 1
        proof = captured.out.split("Signed ledger receipt (all following lines):\n")[1]
        rows = protocol.verify_receipt(proof, expected, public, now=1025)
        assert [row.version for row in rows] == ["20261110000000"]


def test_configured_postgres_role_has_no_write_or_application_table_access():
    import os

    import psycopg
    from psycopg import sql
    from psycopg.conninfo import conninfo_to_dict, make_conninfo

    dsn = os.getenv("ARGUS_DISPOSABLE_DATABASE_URL")
    if not dsn:
        pytest.skip("disposable PostgreSQL is not configured")
    assert conninfo_to_dict(dsn)["host"] in ("127.0.0.1", "localhost")
    role = sql.Identifier("fixture_ledger_reader")
    table = "supabase_migrations.schema_migrations"
    with psycopg.connect(dsn, autocommit=True) as admin:
        admin.execute("create schema supabase_migrations")
        admin.execute(
            f"create table {table} (version text, name text, statements text[])"
        )
        admin.execute("create table public.fixture_ledger_private (id integer)")
        admin.execute(sql.SQL("create role {} login noinherit").format(role))
        try:
            admin.execute(
                sql.SQL("grant usage on schema supabase_migrations to {}").format(role)
            )
            admin.execute(sql.SQL("grant select on " + table + " to {}").format(role))
            reader_dsn = make_conninfo(dsn, user="fixture_ledger_reader")
            with psycopg.connect(reader_dsn, autocommit=True) as reader:
                with reader.cursor() as cursor:
                    gate._assert_ledger_reader_privileges(cursor)
                    with pytest.raises(psycopg.errors.InsufficientPrivilege):
                        cursor.execute(f"delete from {table}")
                    with pytest.raises(psycopg.errors.InsufficientPrivilege):
                        cursor.execute("select * from public.fixture_ledger_private")
                    admin.execute(
                        sql.SQL(
                            "grant select (id) on public.fixture_ledger_private to {}"
                        ).format(role)
                    )
                    with pytest.raises(
                        gate.MigrationGateError, match="not proven least-privilege"
                    ):
                        gate._assert_ledger_reader_privileges(cursor)
        finally:
            admin.execute("drop table public.fixture_ledger_private")
            admin.execute("drop schema supabase_migrations cascade")
            admin.execute(sql.SQL("drop role {}").format(role))


@pytest.mark.parametrize("grant_to", ["public", "reader"])
def test_database_refuses_reader_with_security_definer_execute(grant_to):
    import os

    import psycopg
    from psycopg import sql
    from psycopg.conninfo import conninfo_to_dict, make_conninfo

    dsn = os.getenv("ARGUS_DISPOSABLE_DATABASE_URL")
    if not dsn:
        pytest.skip("disposable PostgreSQL is not configured")
    assert conninfo_to_dict(dsn)["host"] in ("127.0.0.1", "localhost")
    role_name = "fixture_definer_check_reader"
    role = sql.Identifier(role_name)
    table = "supabase_migrations.schema_migrations"
    with psycopg.connect(dsn, autocommit=True) as admin:
        admin.execute("create schema supabase_migrations")
        admin.execute(
            f"create table {table} (version text, name text, statements text[])"
        )
        admin.execute(sql.SQL("create role {} login noinherit").format(role))
        admin.execute("create schema fixture_ledger_access")
        try:
            admin.execute(
                sql.SQL(
                    "grant usage on schema supabase_migrations, "
                    "fixture_ledger_access to {}"
                ).format(role)
            )
            admin.execute(sql.SQL("grant select on " + table + " to {}").format(role))
            admin.execute(
                "create function fixture_ledger_access.marker() returns integer "
                "language sql security definer as $$select 1$$"
            )
            admin.execute(
                "revoke execute on function fixture_ledger_access.marker() from public"
            )
            with psycopg.connect(make_conninfo(dsn, user=role_name)) as reader:
                with reader.cursor() as cursor:
                    gate._assert_ledger_reader_privileges(cursor)
                    grantee = sql.SQL("public") if grant_to == "public" else role
                    admin.execute(
                        sql.SQL(
                            "grant execute on function fixture_ledger_access.marker() to {}"
                        ).format(grantee)
                    )
                    with pytest.raises(
                        gate.MigrationGateError, match="not proven least-privilege"
                    ):
                        gate._assert_ledger_reader_privileges(cursor)
        finally:
            admin.execute("drop schema fixture_ledger_access cascade")
            admin.execute("drop schema supabase_migrations cascade")
            admin.execute(sql.SQL("drop role {}").format(role))
