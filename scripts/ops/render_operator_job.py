"""Entry point for operator tools on a Render API build."""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

import psycopg
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from scripts.ops import apply_approved_migrations as applier
from scripts.ops import production_migration_gate as gate

APPROVAL_REPO = "https://github.com/cuadrao-ai/argus.git"
APPROVAL_BRANCH = "codex/private-alpha-next"
_FULL_SHA = re.compile(r"[0-9a-f]{40}")


class RenderBuild(BaseSettings):
    model_config = SettingsConfigDict(case_sensitive=True, env_file=None)

    RENDER: str = ""
    RENDER_GIT_COMMIT: str = ""


class MigrationSettings(BaseSettings):
    model_config = SettingsConfigDict(case_sensitive=True, env_file=None)

    SUPABASE_URL: str = ""
    DATABASE_URL: SecretStr = SecretStr("")
    CUADRAO_MIGRATION_SSL_ROOT_CERT_PEM: SecretStr = SecretStr("")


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
    settings = MigrationSettings()
    database_url = settings.DATABASE_URL.get_secret_value()
    if not database_url:
        raise applier.ApplyError("DATABASE_URL is not set")
    try:
        host = urlsplit(applier._without_surrounding_quotes(database_url)).hostname
    except ValueError:
        raise applier.ApplyError("DATABASE_URL could not be parsed") from None
    if not applier._plain_host(host or "").endswith(".pooler.supabase.com"):
        raise applier.ApplyError("DATABASE_URL must use the session pooler on port 5432")
    ca = settings.CUADRAO_MIGRATION_SSL_ROOT_CERT_PEM.get_secret_value()
    if not ca.strip():
        raise applier.ApplyError("CUADRAO_MIGRATION_SSL_ROOT_CERT_PEM is not set")
    project_ref = gate._project_ref_from_supabase_url(settings.SUPABASE_URL)
    with TemporaryDirectory(prefix="operator-job-") as scratch:
        root = Path(scratch)
        approval = root / "approval"
        approval.mkdir()
        cert = root / "root.pem"
        cert.write_text(ca, encoding="utf-8")
        cert.chmod(0o600)
        _checkout_approval(approval, args.approval_sha)
        sys.stdout.write(f"approval commit: {args.approval_sha}\n")
        return applier.main(
            apply_args,
            repo_root=approval,
            job_target=applier.HostedJobTarget(project_ref, settings.DATABASE_URL, cert),
        )


_TOOLS: dict[str, Callable[[Sequence[str]], int]] = {
    "apply-approved-migrations": _apply_migrations,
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
    except (applier.ApplyError, gate.MigrationGateError) as exc:
        sys.stderr.write(f"refused: {exc}\n")
    except (OSError, ValueError, subprocess.TimeoutExpired, psycopg.Error) as exc:
        sys.stderr.write(f"refused: operator job failed ({type(exc).__name__})\n")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
