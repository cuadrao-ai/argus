"""Entry point for operator tools on a Render API build."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import unicodedata
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from textwrap import wrap
from time import time
from typing import Any
from urllib.parse import urlsplit

import psycopg
from psycopg.conninfo import make_conninfo
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from scripts.ops import apply_approved_migrations as applier
from scripts.ops import dgii_rnc_import, dgii_rnc_load
from scripts.ops import production_ledger_receipt as ledger
from scripts.ops import production_migration_gate as gate
from scripts.ops.settings_drift import PRODUCTION_IDS_FILE

APPROVAL_REPO = "https://github.com/cuadrao-ai/argus.git"
APPROVAL_BRANCH = "codex/private-alpha-next"
_FULL_SHA = re.compile(r"[0-9a-f]{40}")


class RenderBuild(BaseSettings):
    model_config = SettingsConfigDict(case_sensitive=True, env_file=None)

    RENDER: str = ""
    RENDER_GIT_COMMIT: str = ""
    RENDER_GIT_REPO_SLUG: str = ""
    RENDER_SERVICE_ID: str = ""


class _TargetSettings(BaseSettings):
    model_config = SettingsConfigDict(
        case_sensitive=True, env_file=None, hide_input_in_errors=True
    )

    SUPABASE_URL: str = ""
    CUADRAO_MIGRATION_SSL_ROOT_CERT_PEM: SecretStr = SecretStr("")


class OperatorSettings(_TargetSettings):
    DATABASE_URL: SecretStr = SecretStr("")


class LedgerSettings(_TargetSettings):
    CUADRAO_PRODUCTION_LEDGER_READ_URL: SecretStr = SecretStr("")
    CUADRAO_MIGRATION_LEDGER_SIGNING_KEY: SecretStr = SecretStr("")


class DeletionSettings(BaseSettings):
    model_config = SettingsConfigDict(case_sensitive=True, env_file=None)

    SUPABASE_SERVICE_ROLE_KEY: SecretStr = SecretStr("")


def _git(root: Path, *args: str) -> None:
    result = subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", *args],
        cwd=root,
        env={
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_TERMINAL_PROMPT": "0",
        },
        capture_output=True,
        timeout=120,
        check=False,
    )
    if result.returncode:
        raise applier.ApplyError(f"could not verify approved input: git {args[0]}")


def _checkout_approval(root: Path, approval_sha: str) -> None:
    # Read input from the merged branch even when the next migration has not
    # deployed. Run only the tool from this build, never code from this checkout.
    _git(
        root, "clone", "--no-checkout", "--no-tags", "--single-branch",
        "--filter=blob:none", "--branch", APPROVAL_BRANCH, APPROVAL_REPO, ".",
    )  # fmt: skip
    _git(root, "merge-base", "--is-ancestor", approval_sha, f"origin/{APPROVAL_BRANCH}")
    _git(root, "sparse-checkout", "set", "docs/release-manifests", "supabase/migrations")
    _git(root, "checkout", "--detach", approval_sha)


def _apply_migrations(argv: Sequence[str]) -> int:
    selector = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    selector.add_argument("--approval-sha", required=True)
    args, apply_args = selector.parse_known_args(argv)
    if not _FULL_SHA.fullmatch(args.approval_sha):
        raise applier.ApplyError("--approval-sha must be a full commit SHA")
    with TemporaryDirectory(prefix="operator-job-") as scratch:
        root = Path(scratch)
        target = _service_target(root)
        approval = root / "approval"
        approval.mkdir()
        _checkout_approval(approval, args.approval_sha)
        sys.stdout.write(f"approval commit: {args.approval_sha}\n")
        return applier.main(apply_args, repo_root=approval, job_target=target)


def _service_target(root: Path) -> applier.HostedJobTarget:
    settings = OperatorSettings()
    project_ref = gate._project_ref_from_supabase_url(settings.SUPABASE_URL)
    database_url = _session_url(settings.DATABASE_URL, project_ref)
    cert = _ca_file(root, settings.CUADRAO_MIGRATION_SSL_ROOT_CERT_PEM)
    return applier.HostedJobTarget(project_ref, database_url, cert)


def _ca_file(root: Path, certificate: SecretStr) -> Path:
    ca = certificate.get_secret_value()
    if not ca.strip():
        raise applier.ApplyError("CUADRAO_MIGRATION_SSL_ROOT_CERT_PEM is not set")
    cert = root / "root.pem"
    cert.write_text(ca, encoding="utf-8")
    cert.chmod(0o600)
    return cert


def _session_url(
    database_url: SecretStr, project_ref: str, *, ledger_reader: bool = False
) -> SecretStr:
    """Derive session mode without changing the service's connection settings."""
    setting = "CUADRAO_PRODUCTION_LEDGER_READ_URL" if ledger_reader else "DATABASE_URL"
    url = applier._without_surrounding_quotes(database_url.get_secret_value())
    if not url:
        raise applier.ApplyError(f"{setting} is not set")
    if url != url.strip() or any(unicodedata.category(char) == "Cc" for char in url):
        raise applier.ApplyError(f"{setting} contains whitespace or control characters")
    for name in (*applier._REFUSED_ENVIRONMENT, "PGOPTIONS"):
        if os.getenv(name):
            raise applier.ApplyError(f"{name} is set and could redirect the connection")
    try:
        parts = urlsplit(url)
        port = parts.port
        host = applier._plain_host(parts.hostname or "")
    except ValueError:
        raise applier.ApplyError(f"{setting} could not be parsed") from None
    if parts.scheme not in {"postgres", "postgresql"} or "," in parts.netloc:
        raise applier.ApplyError(f"{setting} must name one PostgreSQL target")
    if "?" in url or "#" in url:
        raise applier.ApplyError(f"{setting} must not carry a query or fragment")
    if not host.endswith(".pooler.supabase.com"):
        raise applier.ApplyError(f"{setting} must use the session pooler host")
    if port not in (5432, 6543):
        raise applier.ApplyError(f"{setting} must name port 5432 or 6543 explicitly")
    user = parts.username or ""
    if ledger_reader:
        if user == f"postgres.{project_ref}" or not re.fullmatch(
            rf"[a-z_][a-z0-9_-]*\.{project_ref}", user
        ):
            raise applier.ApplyError(
                f"{setting} must name a distinct project ledger reader"
            )
    elif user != f"postgres.{project_ref}":
        raise applier.ApplyError(f"{setting} does not carry the service project ref")
    if parts.path != "/postgres" or not parts.password:
        raise applier.ApplyError(
            f"{setting} must name the postgres database and its credentials"
        )
    if port == 6543:
        authority, _, _ = parts.netloc.rpartition(":")
        url = parts._replace(netloc=f"{authority}:5432").geturl()
    return SecretStr(url)


def _download_registry(root: Path) -> None:
    down = Path(__file__).with_name("dgii_rnc_daily.sh").resolve()
    completed = subprocess.run(
        ["bash", str(down), "download"],
        cwd=root,
        env={"PATH": os.environ.get("PATH", os.defpath)},
        timeout=390,
        check=False,
    )
    if completed.returncode:
        raise dgii_rnc_import.RncImportError("registry download failed")


def _tls_options(cert: Path) -> dict[str, str | int]:
    return {
        "sslmode": "verify-full",
        "sslrootcert": str(cert),
        "gssencmode": "disable",
        "connect_timeout": 10,
    }


def _open_job_db(url: str, cert: Path) -> psycopg.Connection:
    return _connect_job_db(url, autocommit=True, **_tls_options(cert))


def _connect_job_db(url: str, **options: Any) -> psycopg.Connection:
    connection = psycopg.connect(url, **options)
    expected = urlsplit(url)
    info = connection.info
    if (
        applier._plain_host(info.host) != applier._plain_host(expected.hostname or "")
        or info.port != expected.port
        or info.user != expected.username
        or info.dbname != "postgres"
    ):
        connection.close()
        raise applier.ApplyError(
            "the connection differs from the service database target"
        )
    return connection


def _refresh_dgii_registry(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(prog="refresh-dgii-registry", allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check-only", action="store_true", help="default; write nothing")
    mode.add_argument("--apply", action="store_true", help="publish the checked registry")
    args = parser.parse_args(argv)
    with TemporaryDirectory(prefix="operator-job-") as scratch:
        root = Path(scratch)
        target = _service_target(root)
        _download_registry(root)
        with _open_job_db(
            target.database_url.get_secret_value(), target.ssl_root_cert
        ) as connection:
            dgii_rnc_load.refresh(
                connection, root / "rnc-csv.zip", root / "rnc-txt.zip", apply=args.apply
            )
    return 0


@contextmanager
def _job_database() -> Iterator[tuple[psycopg.Connection, applier.HostedJobTarget]]:
    with TemporaryDirectory(prefix="operator-job-") as scratch:
        target = _service_target(Path(scratch))
        with _open_job_db(
            target.database_url.get_secret_value(), target.ssl_root_cert
        ) as connection:
            yield connection, target


def _deletion_key() -> SecretStr:
    key = DeletionSettings().SUPABASE_SERVICE_ROLE_KEY
    if not key.get_secret_value().strip():
        raise applier.ApplyError("SUPABASE_SERVICE_ROLE_KEY is not set")
    return key


@contextmanager
def _deletion_service(
    target: applier.HostedJobTarget, role_key: SecretStr
) -> Iterator[Any]:
    from argus.api.account_deletion_runtime import build_service
    from argus.api.business_database import close_business_pool
    from argus.domain.supabase_gateway import _supabase_client_options, create_client
    from argus.log_sink import configure_logging

    configure_logging()
    database_url = make_conninfo(
        target.database_url.get_secret_value(), **_tls_options(target.ssl_root_cert)
    )
    # Build only the existing deletion command, without the product gateway's
    # unrelated readers and without another environment lookup for the target.
    client = create_client(
        f"https://{target.project_ref}.supabase.co",
        role_key.get_secret_value(),
        options=_supabase_client_options(),
    )
    try:
        yield build_service(database_url=database_url, supabase_client=client)
    finally:
        close_business_pool()


def _resume_account_deletions(argv: Sequence[str]) -> int:
    from scripts.ops import resume_account_deletions as resume

    args = resume.parse_args(argv)
    key = _deletion_key()
    with _job_database() as (connection, target):
        if not args.apply:
            return resume.check(connection, limit=args.limit)
        connection.close()
        with _deletion_service(target, key) as service:
            return resume.apply(service, limit=args.limit)


def _force_account_deletion_step(argv: Sequence[str]) -> int:
    from scripts.ops import force_account_deletion_step as force

    args = force.parse_args(argv)
    key = _deletion_key()
    with _job_database() as (connection, target):
        if not args.confirm:
            return force.check(connection, args)
        connection.close()
        with _deletion_service(target, key) as service:
            return force.apply(service, args)


def _rebuild_business_search_index(argv: Sequence[str]) -> int:
    from scripts.ops import rebuild_business_search_index as rebuild

    args = rebuild.parse_args(argv)
    with _job_database() as (connection, _target):
        return rebuild.run(connection, args)


def _read_production_ledger(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="read-production-migration-ledger", allow_abbrev=False
    )
    parser.add_argument("--challenge", required=True)
    args = parser.parse_args(argv)
    challenge = ledger.Challenge.decode(args.challenge)
    challenge.require_fresh(int(time()))
    build = RenderBuild()
    manifest = Path(__file__).resolve().with_name("staging_env_manifest.json")
    service_id = gate.ledger_service_ids(
        manifest.read_bytes(), PRODUCTION_IDS_FILE.read_bytes()
    )[challenge.target]
    if (
        build.RENDER_SERVICE_ID != service_id
        or challenge.service_id != service_id
        or build.RENDER_GIT_REPO_SLUG != challenge.repository
        or build.RENDER_GIT_COMMIT != challenge.build_sha
    ):
        raise gate.MigrationGateError(
            "ledger challenge does not match this service build"
        )

    settings = LedgerSettings()
    project = gate._project_ref_from_supabase_url(settings.SUPABASE_URL)
    if challenge.project_ref != project:
        raise gate.MigrationGateError("ledger challenge does not match this project")
    source = _session_url(
        settings.CUADRAO_PRODUCTION_LEDGER_READ_URL, project, ledger_reader=True
    )
    signer = ledger.signing_key(
        settings.CUADRAO_MIGRATION_LEDGER_SIGNING_KEY.get_secret_value()
    )
    with TemporaryDirectory(prefix="operator-ledger-") as scratch:
        cert = _ca_file(Path(scratch), settings.CUADRAO_MIGRATION_SSL_ROOT_CERT_PEM)
        rows = gate.read_applied_migrations(
            source.get_secret_value(),
            ssl_root_cert=str(cert),
            connect_factory=_connect_job_db,
        )
    proof = ledger.sign_receipt(
        challenge,
        build.RENDER_SERVICE_ID,
        [row.snapshot() for row in rows],
        signer,
        read_at=int(time()),
    )
    sys.stdout.write("Signed ledger receipt (all following lines):\n")
    sys.stdout.write("\n".join(wrap(proof, width=768)) + "\n")
    return 0


_TOOLS: dict[str, Callable[[Sequence[str]], int]] = {
    "apply-approved-migrations": _apply_migrations,
    "read-production-migration-ledger": _read_production_ledger,
    "refresh-dgii-registry": _refresh_dgii_registry,
    "resume-account-deletions": _resume_account_deletions,
    "force-account-deletion-step": _force_account_deletion_step,
    "rebuild-business-search-index": _rebuild_business_search_index,
}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--build-sha", required=True)
    parser.add_argument("tool", choices=_TOOLS)
    parser.add_argument("tool_args", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    try:
        build = RenderBuild()
        if build.RENDER != "true":
            raise applier.ApplyError("this entry point requires a Render build")
        if (
            not _FULL_SHA.fullmatch(args.build_sha)
            or args.build_sha != build.RENDER_GIT_COMMIT
        ):
            raise applier.ApplyError("the Render build SHA does not match --build-sha")
        sys.stdout.write(f"operator job: {args.tool}; build: {args.build_sha}\n")
        return _TOOLS[args.tool](args.tool_args)
    except (
        applier.ApplyError,
        dgii_rnc_import.RncImportError,
        gate.MigrationGateError,
    ) as exc:
        sys.stderr.write(f"refused: {exc}\n")
    except Exception as exc:
        sys.stderr.write(f"refused: operator job failed ({type(exc).__name__})\n")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
