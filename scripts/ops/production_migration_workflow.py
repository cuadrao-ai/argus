"""Prepare and verify production migration evidence from trusted main only."""

from __future__ import annotations

import base64
import io
import json
import re
import secrets
import subprocess
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx
from loguru import logger
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from scripts.ops import production_ledger_receipt as ledger
from scripts.ops import production_migration_gate as gate

STATUS_CONTEXT = "production-migration-gate"
_WORKFLOW_PATH = ".github/workflows/production-migration-gate.yml"
_EXACT_SHA = re.compile(r"[0-9a-f]{40}")
_GITHUB_API = "https://api.github.com"
_GITHUB_SERVER = "https://github.com"
_CHALLENGE_FILE = "production-ledger-challenge.txt"
_ARCHIVE_LIMIT = 8_192
_ARTIFACT_ORIGINS = (".blob.core.windows.net", ".actions.githubusercontent.com")


class WorkflowSettings(BaseSettings):
    model_config = SettingsConfigDict(
        case_sensitive=True, env_file=None, hide_input_in_errors=True
    )

    GITHUB_REF: str
    GITHUB_SHA: str
    GITHUB_REPOSITORY: str
    GITHUB_RUN_ID: str
    GITHUB_RUN_ATTEMPT: str
    GITHUB_SERVER_URL: str
    GITHUB_API_URL: str
    GITHUB_STEP_SUMMARY: Path
    GH_TOKEN: SecretStr
    PR_NUMBER: str
    RUNNER_TEMP: Path
    PATH: str
    GATE_ACTION: Literal["prepare", "verify"]
    GATE_MODE: Literal["promotion", "landed"]
    GATE_TARGET: gate.GateTarget
    PREPARE_RUN_ID: str = ""
    LEDGER_RECEIPT: str = ""
    CUADRAO_MIGRATION_LEDGER_VERIFY_KEY: str = ""
    CUADRAO_MIGRATION_LEDGER_RENDER_BUILD_SHA: str = ""
    CUADRAO_MIGRATION_LEDGER_STAGING_PROJECT_REF: str = ""
    CUADRAO_MIGRATION_LEDGER_STAGING_VERIFY_KEY: str = ""
    CUADRAO_MIGRATION_LEDGER_STAGING_RENDER_BUILD_SHA: str = ""

    @property
    def production(self) -> bool:
        return self.GATE_TARGET == "production"

    def ledger_build(self) -> str:
        if self.production:
            return self.CUADRAO_MIGRATION_LEDGER_RENDER_BUILD_SHA
        return self.CUADRAO_MIGRATION_LEDGER_STAGING_RENDER_BUILD_SHA

    def ledger_key(self) -> str:
        production = self.CUADRAO_MIGRATION_LEDGER_VERIFY_KEY
        staging = self.CUADRAO_MIGRATION_LEDGER_STAGING_VERIFY_KEY
        if production and production == staging:
            raise ValueError("staging and production verification keys must differ")
        key = production if self.production else staging
        decoded = base64.b64decode(key, validate=True)
        if len(decoded) != 32 or base64.b64encode(decoded).decode("ascii") != key:
            raise ValueError("target verification key is missing or invalid")
        return key


def _headers(settings: WorkflowSettings) -> dict[str, str]:
    return {"Authorization": f"Bearer {settings.GH_TOKEN.get_secret_value()}"}


def request_json(
    settings: WorkflowSettings, route: str, body: dict[str, object] | None = None
) -> dict[str, Any]:
    with httpx.Client(timeout=30, follow_redirects=False, trust_env=False) as client:
        response = client.request(
            "POST" if body is not None else "GET",
            f"{_GITHUB_API}/repos/{settings.GITHUB_REPOSITORY}/{route}",
            headers=_headers(settings),
            json=body,
        )
        response.raise_for_status()
        payload = response.json()
    if not isinstance(payload, dict):
        raise ValueError("invalid metadata response")
    return payload


def _number(value: str) -> int:
    if not re.fullmatch(r"[1-9][0-9]{0,15}", value) or int(value) > 2**53 - 1:
        raise ValueError("invalid dispatch number")
    return int(value)


def _candidate(settings: WorkflowSettings, number: int) -> str:
    main = request_json(settings, "git/ref/heads/main")["object"]
    if main["type"] != "commit" or main["sha"] != settings.GITHUB_SHA:
        raise ValueError("protected main changed")
    pr = request_json(settings, f"pulls/{number}")
    sha = pr["head"]["sha"]
    if (
        pr["number"] != number
        or pr["base"]["ref"] != "main"
        or pr["base"]["repo"]["full_name"] != settings.GITHUB_REPOSITORY
        or not isinstance(sha, str)
        or not _EXACT_SHA.fullmatch(sha)
    ):
        raise ValueError("invalid promotion")
    if settings.GATE_MODE == "promotion":
        if pr["state"] != "open":
            raise ValueError("promotion is not open")
        return sha
    if pr["merged"] is not True or pr["merge_commit_sha"] != settings.GITHUB_SHA:
        raise ValueError("landed main does not match the promotion merge")
    return settings.GITHUB_SHA


def _status_context(settings: WorkflowSettings) -> str:
    return (
        STATUS_CONTEXT
        if settings.GATE_MODE == "promotion"
        else f"{STATUS_CONTEXT}-landed"
    )


def _run_url(settings: WorkflowSettings, run_id: int) -> str:
    return f"{_GITHUB_SERVER}/{settings.GITHUB_REPOSITORY}/actions/runs/{run_id}"


def _publish(settings: WorkflowSettings, sha: str, state: str) -> None:
    if not settings.production:
        raise ValueError("staging rehearsal cannot publish a promotion status")
    request_json(
        settings,
        f"statuses/{sha}",
        {
            "state": state,
            "context": _status_context(settings),
            "description": f"Production migration verification: {state}",
            "target_url": _run_url(settings, _number(settings.GITHUB_RUN_ID)),
        },
    )


def _run(
    command: list[str], root: Path, environ: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=root,
        env=environ,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def _fetch_candidate(
    settings: WorkflowSettings, root: Path, number: int, sha: str
) -> None:
    public_env = {"PATH": settings.PATH, "GIT_TERMINAL_PROMPT": "0"}
    origin = f"{_GITHUB_SERVER}/{settings.GITHUB_REPOSITORY}.git"
    authorization = base64.b64encode(
        f"x-access-token:{settings.GH_TOKEN.get_secret_value()}".encode()
    ).decode("ascii")
    # Do not put the one-shot header in argv or a persisted git config.
    fetch_env = {
        **public_env,
        "GIT_CONFIG_COUNT": "2",
        "GIT_CONFIG_KEY_0": f"http.{origin}.extraheader",
        "GIT_CONFIG_VALUE_0": f"AUTHORIZATION: basic {authorization}",
        "GIT_CONFIG_KEY_1": "http.followRedirects",
        "GIT_CONFIG_VALUE_1": "false",
    }
    fetched = _run(
        ["git", "fetch", "--no-tags", origin, f"refs/pull/{number}/head"], root, fetch_env
    )
    resolved = _run(
        ["git", "rev-parse", "--verify", "FETCH_HEAD^{commit}"], root, public_env
    )
    if (
        fetched.returncode != 0
        or resolved.returncode != 0
        or resolved.stdout.strip() != sha
    ):
        raise ValueError("candidate fetch did not resolve the expected head")


def _artifact_token(settings: WorkflowSettings, artifact_id: int) -> str:
    url = f"{_GITHUB_API}/repos/{settings.GITHUB_REPOSITORY}/actions/artifacts/{artifact_id}/zip"
    with httpx.Client(timeout=30, follow_redirects=False, trust_env=False) as client:
        response = client.get(url, headers=_headers(settings))
        if response.status_code != 302:
            raise ValueError("challenge artifact redirect missing")
        redirect = urlsplit(response.headers["location"])
        if (
            redirect.scheme != "https"
            or redirect.username is not None
            or redirect.password is not None
            or redirect.port not in (None, 443)
            or not (redirect.hostname or "").endswith(_ARTIFACT_ORIGINS)
        ):
            raise ValueError("unexpected challenge artifact origin")
        archive = bytearray()
        with client.stream("GET", redirect.geturl()) as download:
            download.raise_for_status()
            for chunk in download.iter_bytes(chunk_size=1024):
                archive.extend(chunk)
                if len(archive) > _ARCHIVE_LIMIT:
                    raise ValueError("challenge artifact is too large")
    with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
        (info,) = bundle.infolist()
        if info.filename != _CHALLENGE_FILE or not 0 < info.file_size <= 1025:
            raise ValueError("invalid challenge artifact contents")
        return bundle.read(info).decode("ascii").strip()


def _trusted_challenge(settings: WorkflowSettings, prepare_id: int) -> ledger.Challenge:
    run = request_json(settings, f"actions/runs/{prepare_id}")
    if (
        run["id"] != prepare_id
        or run["path"] != _WORKFLOW_PATH
        or run["head_sha"] != settings.GITHUB_SHA
        or run["head_branch"] != "main"
        or run["head_repository"]["full_name"] != settings.GITHUB_REPOSITORY
        or run["event"] != "workflow_dispatch"
        or run["status"] != "completed"
        or run["conclusion"] != "success"
    ):
        raise ValueError("untrusted prepare run")
    attempt = _number(str(run["run_attempt"]))
    name = f"production-ledger-challenge-{attempt}"
    artifacts = request_json(settings, f"actions/runs/{prepare_id}/artifacts?name={name}")
    (artifact,) = artifacts["artifacts"]
    if artifact["name"] != name or artifact["expired"] is not False:
        raise ValueError("trusted challenge artifact is unavailable")
    return ledger.Challenge.decode(
        _artifact_token(settings, _number(str(artifact["id"])))
    )


def _require_pending(settings: WorkflowSettings, sha: str, prepare_id: int) -> None:
    statuses = request_json(settings, f"commits/{sha}/status")["statuses"]
    current = next(
        (status for status in statuses if status["context"] == _status_context(settings)),
        None,
    )
    if (
        current is None
        or current["state"] != "pending"
        or current["target_url"] != _run_url(settings, prepare_id)
    ):
        raise ValueError("challenge is no longer the pending check")


def _write_report(
    path: Path,
    sha: str,
    settings: WorkflowSettings,
    report: dict[str, object],
    state: str,
) -> None:
    evidence = {
        **report,
        "candidate_sha": sha,
        "trusted_sha": settings.GITHUB_SHA,
        "gate_target": settings.GATE_TARGET,
        "publication_status": state,
        "checked_at": datetime.fromtimestamp(time.time(), timezone.utc)
        .isoformat()
        .replace("+00:00", "Z"),
    }
    path.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")


def run_promotion(settings: WorkflowSettings, *, repo_root: Path | None = None) -> int:
    root = repo_root or Path(__file__).resolve().parents[2]
    output = settings.RUNNER_TEMP / "production-migration-gate.json"
    sha = None
    owned_pending = False
    try:
        if (
            settings.GITHUB_REF != "refs/heads/main"
            or settings.GITHUB_SERVER_URL != _GITHUB_SERVER
            or settings.GITHUB_API_URL != _GITHUB_API
            or not _EXACT_SHA.fullmatch(settings.GITHUB_SHA)
            or not re.fullmatch(
                r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+", settings.GITHUB_REPOSITORY
            )
            or settings.GITHUB_REPOSITORY.split("/")[-1] in {".", ".."}
            or not settings.GH_TOKEN.get_secret_value()
        ):
            raise ValueError("untrusted deployment dispatch")
        number = _number(settings.PR_NUMBER)
        run_id = _number(settings.GITHUB_RUN_ID)
        _number(settings.GITHUB_RUN_ATTEMPT)
        gate._verify_checkout_head(root, settings.GITHUB_SHA)
        sha = _candidate(settings, number)
        build = settings.ledger_build()
        if settings.GATE_ACTION == "prepare":
            (settings.RUNNER_TEMP / _CHALLENGE_FILE).unlink(missing_ok=True)
            if settings.production:
                _publish(settings, sha, "pending")
                owned_pending = True
        else:
            prepare_id = _number(settings.PREPARE_RUN_ID)
            if settings.production:
                _require_pending(settings, sha, prepare_id)
                owned_pending = True

        if not _EXACT_SHA.fullmatch(build):
            raise ValueError("target ledger build pin is missing or invalid")
        if (
            settings.production
            and _run(
                ["git", "merge-base", "--is-ancestor", build, settings.GITHUB_SHA],
                root,
                {"PATH": settings.PATH},
            ).returncode
            != 0
        ):
            raise ValueError("production ledger build is not on protected main")
        target = gate.load_gate_contract(
            root,
            settings.GITHUB_SHA,
            target=settings.GATE_TARGET,
            staging_project_ref=settings.CUADRAO_MIGRATION_LEDGER_STAGING_PROJECT_REF,
        )
        key = settings.ledger_key()
        identities = {
            "repository": settings.GITHUB_REPOSITORY,
            "pull_request": number,
            "mode": settings.GATE_MODE,
            "candidate_sha": sha,
            "workflow_sha": settings.GITHUB_SHA,
            "build_sha": build,
            "project_ref": target.project_ref,
            "service_name": target.service_name,
            "target": settings.GATE_TARGET,
        }
        if settings.GATE_ACTION == "verify":
            challenge = _trusted_challenge(settings, prepare_id)
            if any(
                getattr(challenge, field) != expected
                for field, expected in identities.items()
            ):
                raise ValueError(
                    "challenge is for a different target, candidate or build"
                )
            rows = ledger.verify_receipt(
                settings.LEDGER_RECEIPT, challenge, key, now=int(time.time())
            )

        if settings.GATE_MODE == "promotion":
            _fetch_candidate(settings, root, number, sha)
        migrations = gate.read_candidate_migrations(root, sha)
        if _candidate(settings, number) != sha:
            raise ValueError("candidate changed")
        if settings.GATE_ACTION == "prepare":
            nonce = secrets.token_hex(32)
            challenge = ledger.Challenge.model_validate(
                {**identities, "nonce": nonce, "issued_at": int(time.time())}
            )
            token = challenge.encode()
            (settings.RUNNER_TEMP / _CHALLENGE_FILE).write_text(
                token + "\n", encoding="ascii"
            )
            with settings.GITHUB_STEP_SUMMARY.open("a", encoding="utf-8") as summary:
                summary.write(
                    f"Start this one-off on {target.service_name}. "
                    f"Then verify using prepare run {run_id} and its signed receipt.\n\n"
                    "    poetry run python -m scripts.ops.render_operator_job "
                    f"--build-sha {build} read-production-migration-ledger --challenge {token}\n"
                )
            return 0

        report = gate.build_migration_report(
            candidate_sha=sha,
            target=gate.ProductionDatabaseTarget(target.project_ref, "not_exported"),
            candidate_migrations=migrations,
            applied_migrations=rows,
            reconciled_candidate_catalog_sha256=(
                gate._RECONCILED_CANDIDATE_CATALOG_SHA256 if settings.production else None
            ),
            reconciled_production_ledger_sha256s=(
                gate._RECONCILED_PRODUCTION_LEDGER_SHA256S
                if settings.production
                else None
            ),
        )
        report["render_build_sha"] = build
        report["prepare_run_id"] = prepare_id
        if not settings.production:
            report["staging_target"] = report.pop("production_target")
            report["landing_verification"] = {"status": "not_applicable_staging"}
        elif settings.GATE_MODE == "landed":
            report["landing_verification"] = {
                "status": "verified",
                "remote_ref": "refs/heads/main",
                "resolved_sha": sha,
            }
        else:
            report["landing_verification"] = {"status": "not_requested_pre_landing"}
        state = "success" if report["status"] == "pass" else "failure"
        if _candidate(settings, number) != sha:
            raise ValueError("candidate changed before publication")
        if settings.production:
            _require_pending(settings, sha, prepare_id)
        challenge.require_fresh(int(time.time()))
        _write_report(
            output, sha, settings, report, state if settings.production else "report_only"
        )
        if settings.production:
            _publish(settings, sha, state)
            return int(state != "success")
        return 0
    except Exception:
        if owned_pending and sha is not None:
            try:
                _write_report(
                    output,
                    sha,
                    settings,
                    {"status": "blocked", "stop_reasons": ["gate_execution_failed"]},
                    "error",
                )
                _require_pending(
                    settings,
                    sha,
                    run_id if settings.GATE_ACTION == "prepare" else prepare_id,
                )
                _publish(settings, sha, "error")
            except Exception:
                pass
        logger.error("Promotion verification did not establish a successful result.")
        return 1


def main() -> int:
    try:
        settings = WorkflowSettings()
    except Exception:
        logger.error("Promotion workflow configuration is invalid.")
        return 1
    return run_promotion(settings)


if __name__ == "__main__":
    raise SystemExit(main())
