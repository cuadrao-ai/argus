from __future__ import annotations

import json
import subprocess
from importlib import import_module
from types import SimpleNamespace

import pytest

from scripts.ops import production_migration_gate as gate
from scripts.ops.tests.test_production_ledger_receipt import keys
from scripts.ops.tests.test_production_migration_gate import _candidate_repo


@pytest.fixture
def fixture(tmp_path, monkeypatch):
    workflow = import_module("scripts.ops.production_migration_workflow")
    protocol = import_module("scripts.ops.production_ledger_receipt")
    key, verifier = keys()
    state = SimpleNamespace(
        settings={
            "GITHUB_REF": "refs/heads/main",
            "GITHUB_SHA": "b" * 40,
            "GITHUB_REPOSITORY": "cuadrao-ai/argus",
            "GITHUB_RUN_ID": "222",
            "GITHUB_RUN_ATTEMPT": "1",
            "GITHUB_SERVER_URL": "https://github.com",
            "GITHUB_API_URL": "https://api.github.com",
            "GH_TOKEN": "fixture-github-token",
            "PR_NUMBER": "12",
            "RUNNER_TEMP": tmp_path,
            "GITHUB_STEP_SUMMARY": tmp_path / "summary",
            "PATH": "/usr/bin:/bin",
            "CUADRAO_MIGRATION_LEDGER_VERIFY_KEY": verifier,
            "CUADRAO_MIGRATION_LEDGER_RENDER_BUILD_SHA": "c" * 40,
            "GATE_ACTION": "prepare",
            "GATE_MODE": "promotion",
            "GATE_TARGET": "production",
        },
        head="a" * 40,
        main="b" * 40,
        pending=None,
        posts=[],
        commands=[],
        path=".github/workflows/production-migration-gate.yml",
        candidate=[
            gate.CandidateMigration.from_source(
                "supabase/migrations/20261110000000_marker.sql", "select 1;"
            )
        ],
        now=1_000,
        key=key,
        repo=tmp_path,
        workflow=workflow,
        artifact_token=workflow._artifact_token,
        real_gate_contract=gate.load_gate_contract,
        protocol=protocol,
        moved=False,
        prepare_conclusion="success",
    )
    repository = state.settings["GITHUB_REPOSITORY"]

    def github(_settings, route, body=None):
        if body is not None:
            state.posts.append((route, body["state"], body["context"]))
            state.pending = body
            return {}
        if route == "git/ref/heads/main":
            return {"object": {"type": "commit", "sha": state.main}}
        if route == "pulls/12":
            return {
                "number": 12,
                "state": "open"
                if state.settings["GATE_MODE"] == "promotion"
                else "closed",
                "merged": state.settings["GATE_MODE"] == "landed",
                "merge_commit_sha": state.main,
                "base": {"ref": "main", "repo": {"full_name": repository}},
                "head": {"sha": state.head},
            }
        if route.startswith("commits/") and route.endswith("/status"):
            return {"statuses": [state.pending]}
        if route == "actions/runs/222":
            return {
                "id": 222,
                "run_attempt": 1,
                "status": "completed",
                "conclusion": state.prepare_conclusion,
                "event": "workflow_dispatch",
                "head_sha": state.settings["GITHUB_SHA"],
                "head_branch": "main",
                "path": state.path,
                "head_repository": {"full_name": repository},
            }
        if route == "actions/runs/222/artifacts?name=production-ledger-challenge-1":
            return {
                "artifacts": [
                    {"id": 444, "name": "production-ledger-challenge-1", "expired": False}
                ]
            }
        pytest.fail(f"Unexpected API request {route}")

    def run(command, *_args, **_kwargs):
        state.commands.append(command)
        assert command[0] == "git"
        stdout = state.head if "FETCH_HEAD^{commit}" in command else ""
        return subprocess.CompletedProcess(command, 0, stdout, "")

    def tree(_root, _sha):
        if state.moved and state.settings["GATE_ACTION"] == "verify":
            state.head = "f" * 40
        return state.candidate

    monkeypatch.setattr(workflow, "request_json", github)
    monkeypatch.setattr(workflow, "_run", run)
    monkeypatch.setattr(workflow.time, "time", lambda: state.now)
    monkeypatch.setattr(workflow.gate, "_verify_checkout_head", lambda *_args: None)
    monkeypatch.setattr(
        workflow.gate,
        "load_gate_contract",
        lambda *_args, **_kwargs: gate.MigrationGateContract("d" * 20, "srv-fixtureproduction0"),
    )
    monkeypatch.setattr(workflow.gate, "read_candidate_migrations", tree)
    monkeypatch.setattr(workflow, "_artifact_token", lambda *_args: state.challenge)
    monkeypatch.setattr(
        gate,
        "read_applied_migrations",
        lambda *_a, **_k: pytest.fail("GitHub cannot read DB"),
    )
    return state


def run(fixture):
    module = fixture.workflow
    return module.run_promotion(
        module.WorkflowSettings(**fixture.settings), repo_root=fixture.repo
    )


def prepare_and_sign(fixture, *, missing=False):
    assert run(fixture) == 0
    challenge_file = fixture.repo / "production-ledger-challenge.txt"
    fixture.challenge = challenge_file.read_text().strip()
    expected = fixture.protocol.Challenge.decode(fixture.challenge)
    rows = (
        []
        if missing
        else [
            gate.AppliedMigration(
                fixture.candidate[0].version,
                fixture.candidate[0].name,
                fixture.candidate[0].statements,
            ).snapshot()
        ]
    )
    receipt = fixture.protocol.sign_receipt(
        expected, expected.service_id, rows, fixture.key, read_at=fixture.now
    )
    fixture.settings.update(
        {
            "GATE_ACTION": "verify",
            "PREPARE_RUN_ID": "222",
            "LEDGER_RECEIPT": receipt,
            "GITHUB_RUN_ID": "333",
        }
    )


@pytest.mark.parametrize("mode", ["promotion", "landed"])
@pytest.mark.parametrize("missing", [True, False])
def test_only_github_compares_the_signed_rows_and_publishes(mode, missing, fixture):
    fixture.settings["GATE_MODE"] = mode
    if mode == "landed":
        fixture.head = fixture.main
    prepare_and_sign(fixture, missing=missing)
    assert run(fixture) == int(missing)
    context = "production-migration-gate" + ("-landed" if mode == "landed" else "")
    assert fixture.posts == [
        ("statuses/" + fixture.head, "pending", context),
        ("statuses/" + fixture.head, "failure" if missing else "success", context),
    ]
    report = json.loads((fixture.repo / "production-migration-gate.json").read_text())
    assert report["status"] == ("blocked" if missing else "pass")
    assert report["candidate_sha"] == fixture.head
    assert report["trusted_sha"] == fixture.main
    if mode == "landed":
        assert report["landing_verification"]["resolved_sha"] == fixture.main
        assert not any("refs/pull/12/head" in entry for entry in fixture.commands)


@pytest.mark.parametrize(
    "defect",
    [
        "old",
        "untrusted_artifact",
        "failed_prepare",
        "empty",
        "main_changed",
        "candidate_changed",
        "candidate_moved_during_compare",
        "superseded",
        "wrong_receipt",
    ],
)
def test_invalid_evidence_never_sets_success(defect, fixture):
    prepare_and_sign(fixture)
    if defect == "old":
        fixture.now += fixture.protocol.CHALLENGE_TTL + 1
    if defect == "failed_prepare":
        fixture.prepare_conclusion = "failure"
    if defect == "untrusted_artifact":
        fixture.path = ".github/workflows/other.yml"
    if defect == "empty":
        fixture.settings["LEDGER_RECEIPT"] = ""
    if defect == "main_changed":
        fixture.main = "f" * 40
    if defect == "candidate_changed":
        fixture.head = "f" * 40
    if defect == "candidate_moved_during_compare":
        fixture.moved = True
    if defect == "superseded":
        fixture.pending["target_url"] += "1"
    if defect == "wrong_receipt":
        fixture.settings["LEDGER_RECEIPT"] = "nothing-signed"
    assert run(fixture) != 0
    assert not any(state == "success" for _, state, _ in fixture.posts)


def test_successful_receipt_cannot_be_replayed(fixture):
    prepare_and_sign(fixture)
    assert run(fixture) == 0
    posts = fixture.posts[:]
    assert run(fixture) != 0
    assert fixture.posts == posts


def test_wrong_workflow_ref_stops_before_fetch_or_publication(fixture):
    fixture.settings["GITHUB_REF"] = "refs/heads/untrusted"
    assert run(fixture) != 0
    assert fixture.posts == fixture.commands == []


def test_prepare_requires_a_reviewed_ancestor_build(fixture, monkeypatch):
    def refuse(command, *_args, **_kwargs):
        assert "merge-base" in command
        return subprocess.CompletedProcess(command, 1, "", "")

    monkeypatch.setattr(fixture.workflow, "_run", refuse)
    assert run(fixture) != 0
    assert not any(state == "success" for _, state, _ in fixture.posts)


def test_landed_mode_requires_new_proof_of_the_actual_squash_sha(fixture):
    fixture.settings["GATE_MODE"] = "landed"
    assert fixture.head != fixture.main
    prepare_and_sign(fixture)
    assert run(fixture) == 0
    assert fixture.posts[-1] == (
        "statuses/" + fixture.main,
        "success",
        "production-migration-gate-landed",
    )


def test_evidence_write_failure_cannot_publish_success(fixture):
    prepare_and_sign(fixture)
    (fixture.repo / "production-migration-gate.json").mkdir()
    assert run(fixture) != 0
    assert not any(state == "success" for _, state, _ in fixture.posts)


@pytest.mark.parametrize("valid_origin", [False, True])
def test_challenge_download_does_not_forward_the_github_token(
    valid_origin, fixture, monkeypatch
):
    import io
    import zipfile

    import httpx

    real = httpx.Client
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr(
            zipfile.ZipInfo("production-ledger-challenge.txt"), "fixture-token"
        )
    hosts = []

    def handle(request):
        host = request.url.host
        hosts.append(host)
        if host == "api.github.com":
            assert request.headers["Authorization"] == "Bearer fixture-github-token"
            redirect = (
                "fixtures.blob.core.windows.net" if valid_origin else "fixture.invalid"
            )
            return httpx.Response(302, headers={"Location": f"https://{redirect}/test"})
        assert "Authorization" not in request.headers
        return httpx.Response(200, content=data.getvalue())

    monkeypatch.setattr(
        fixture.workflow.httpx,
        "Client",
        lambda **kwargs: real(transport=httpx.MockTransport(handle), **kwargs),
    )
    settings = fixture.workflow.WorkflowSettings(**fixture.settings)
    if valid_origin:
        assert fixture.artifact_token(settings, 444) == "fixture-token"
        assert hosts == ["api.github.com", "fixtures.blob.core.windows.net"]
    else:
        with pytest.raises(ValueError, match="unexpected challenge artifact origin"):
            fixture.artifact_token(settings, 444)
        assert hosts == ["api.github.com"]


def test_candidate_fetch_is_authenticated_only_for_the_known_origin(fixture, monkeypatch):
    calls = []

    def run(command, _root, environment):
        calls.append((command, environment))
        assert "fixture-github-token" not in " ".join(command)
        output = "" if "fetch" in command else fixture.head
        return subprocess.CompletedProcess(command, 0, output, "")

    monkeypatch.setattr(fixture.workflow, "_run", run)
    settings = fixture.workflow.WorkflowSettings(**fixture.settings)
    fixture.workflow._fetch_candidate(settings, fixture.repo, 12, fixture.head)
    fetch, resolved = calls
    assert fetch[0] == [
        "git",
        "fetch",
        "--no-tags",
        "https://github.com/cuadrao-ai/argus.git",
        "refs/pull/12/head",
    ]
    assert (
        fetch[1]["GIT_CONFIG_KEY_0"]
        == "http.https://github.com/cuadrao-ai/argus.git.extraheader"
    )
    assert fetch[1]["GIT_CONFIG_VALUE_1"] == "false"
    assert "GIT_CONFIG_VALUE_0" not in resolved[1]


@pytest.mark.parametrize("case", ["matching", "missing", "production", "wrong_project"])
def test_staging_challenge_uses_staging_identity_and_is_report_only(
    case, fixture, monkeypatch
):
    staging_ref = "r" * 20
    fixture.repo, fixture.main = _candidate_repo(
        fixture.repo, project_ref="d" * 20, staging_ref=staging_ref
    )
    fixture.settings.update(
        GATE_TARGET="staging",
        GITHUB_SHA=fixture.main,
        RUNNER_TEMP=fixture.repo,
        GITHUB_STEP_SUMMARY=fixture.repo / "summary",
        CUADRAO_MIGRATION_LEDGER_STAGING_RENDER_BUILD_SHA="e" * 40,
    )
    key, verifier = keys()
    fixture.settings["CUADRAO_MIGRATION_LEDGER_STAGING_VERIFY_KEY"] = verifier
    monkeypatch.setattr(gate, "load_gate_contract", fixture.real_gate_contract)
    assert run(fixture) == 0
    fixture.challenge = (
        (fixture.repo / "production-ledger-challenge.txt").read_text().strip()
    )
    expected = fixture.protocol.Challenge.decode(fixture.challenge)
    assert fixture.posts == []
    assert expected.project_ref == staging_ref
    assert expected.build_sha == "e" * 40
    assert expected.service_id == "srv-fixturestage0"
    assert expected.target == "staging"
    assert expected.service_id in fixture.settings["GITHUB_STEP_SUMMARY"].read_text()
    if case == "wrong_project":
        expected = expected.model_copy(update={"project_ref": "f" * 20})
        fixture.challenge = expected.encode()
    row = fixture.candidate[0]
    receipt = fixture.protocol.sign_receipt(
        expected,
        expected.service_id,
        []
        if case == "missing"
        else [gate.AppliedMigration(row.version, row.name, row.statements).snapshot()],
        key,
        read_at=fixture.now,
    )
    fixture.settings.update(
        GATE_ACTION="verify",
        PREPARE_RUN_ID="222",
        LEDGER_RECEIPT=receipt,
        GITHUB_RUN_ID="333",
    )
    if case == "production":
        fixture.settings["GATE_TARGET"] = "production"
        # Make a production pending record exist so rejection is the target check.
        fixture.pending = {
            "context": "production-migration-gate",
            "state": "pending",
            "target_url": "https://github.com/cuadrao-ai/argus/actions/runs/222",
        }
        assert run(fixture) != 0
        assert all(state != "success" for _, state, _ in fixture.posts)
    elif case == "wrong_project":
        assert run(fixture) != 0
        assert fixture.posts == []
        assert not (fixture.repo / "production-migration-gate.json").exists()
    else:
        assert run(fixture) == 0
        report = json.loads((fixture.repo / "production-migration-gate.json").read_text())
        assert report["publication_status"] == "report_only"
        assert report["gate_target"] == "staging"
        assert report["status"] == ("blocked" if case == "missing" else "pass")
        assert "production_target" not in report
        assert report["staging_target"]["project_ref"] == expected.project_ref
        assert fixture.posts == []


def test_verify_skips_prepare_tests_but_prepare_cannot_skip_them():
    from pathlib import Path

    import yaml

    workflow = yaml.safe_load(
        Path(".github/workflows/production-migration-gate.yml").read_text()
    )
    jobs = workflow["jobs"]
    assert "inputs.gate_action == 'prepare'" in jobs["gate-tests"]["if"]
    verify = jobs["production-migration-gate"]
    assert "inputs.gate_action == 'verify'" in verify["if"]
    assert "needs.gate-tests.result == 'skipped'" in verify["if"]
    assert "needs.gate-tests.result == 'success'" in verify["if"]
    assert sum("poetry install" in step.get("run", "") for step in verify["steps"]) == 1


def test_production_never_authenticates_a_receipt_signed_with_staging_key(fixture):
    prepare_and_sign(fixture)
    stage_signer, stage_verifier = keys()
    fixture.settings["CUADRAO_MIGRATION_LEDGER_STAGING_VERIFY_KEY"] = stage_verifier
    expected = fixture.protocol.Challenge.decode(fixture.challenge)
    fixture.settings["LEDGER_RECEIPT"] = fixture.protocol.sign_receipt(
        expected, expected.service_id, [], stage_signer, read_at=fixture.now
    )
    assert run(fixture) == 1
    assert all(state != "success" for _, state, _ in fixture.posts)


def test_challenge_budget_allows_handoff_but_is_bounded(fixture):
    prepare_and_sign(fixture)
    assert 10 * 60 < fixture.protocol.CHALLENGE_TTL <= 30 * 60
    fixture.now += fixture.protocol.CHALLENGE_TTL
    assert run(fixture) == 0


def test_two_environments_cannot_share_a_verification_key(fixture):
    fixture.settings["CUADRAO_MIGRATION_LEDGER_STAGING_VERIFY_KEY"] = fixture.settings[
        "CUADRAO_MIGRATION_LEDGER_VERIFY_KEY"
    ]
    assert run(fixture) == 1
    assert not (fixture.repo / "production-ledger-challenge.txt").exists()
    assert all(state != "success" for _, state, _ in fixture.posts)
