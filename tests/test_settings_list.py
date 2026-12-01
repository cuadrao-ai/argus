"""The settings list agrees with the names code reads."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
CHECKER = ROOT / "scripts" / "ci" / "check_settings_list.py"
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"


def write(repo: Path, path: str, text: str) -> None:
    target = repo / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


def setting(name: str, *, kind: str = "limit", removal: bool = False) -> dict:
    item: dict = {"name": name, "kind": kind}
    if removal:
        item["removal_issue"] = 1803
    return item


def dump(repo: Path, settings: list[dict]) -> None:
    write(repo, "scripts/ops/settings_list.json", json.dumps({"version": 1, "settings": settings}))


def run(repo: Path) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.pop("GITHUB_EVENT_PATH", None)
    env.pop("PR_BASE_SHA", None)
    return subprocess.run(
        [sys.executable, str(CHECKER), "--root", str(repo)],
        cwd=repo,
        capture_output=True,
        text=True,
        env=env,
    )


def test_os_environ_get_is_a_read(tmp_path: Path) -> None:
    write(tmp_path, "src/app.py", 'import os\nos.environ.get("CUADRAO_DEMO_ENABLED")\n')
    dump(tmp_path, [])
    result = run(tmp_path)
    assert result.returncode == 1
    assert result.stderr == "CUADRAO_DEMO_ENABLED is read and is not in the settings list.\n"


def test_a_script_read_keeps_a_listed_setting_live(tmp_path: Path) -> None:
    write(tmp_path, "scripts/ci/deploy.py", 'import os\nos.environ.get("RENDER_API_KEY")\n')
    dump(tmp_path, [setting("RENDER_API_KEY", kind="secret")])
    result = run(tmp_path)
    assert result.returncode == 0, result.stderr


def test_script_only_ci_metadata_does_not_expand_the_application_list(tmp_path: Path) -> None:
    write(tmp_path, "scripts/ci/deploy.py", 'import os\nos.getenv("GITHUB_RUN_ID")\n')
    dump(tmp_path, [])
    result = run(tmp_path)
    assert result.returncode == 0, result.stderr


def test_script_test_reads_do_not_count(tmp_path: Path) -> None:
    write(tmp_path, "scripts/ops/tests/test_config.py", 'import os\nos.getenv("CUADRAO_TEST_ONLY")\n')
    dump(tmp_path, [])
    result = run(tmp_path)
    assert result.returncode == 0, result.stderr


def test_a_server_env_property_is_a_read(tmp_path: Path) -> None:
    folder = "w" + "eb"
    target = tmp_path.joinpath(folder, "server", "hook.ts")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        'export const on = env.CUADRAO_AUTH_EMAIL_HOOK_ENABLED === "true"\n',
        encoding="utf-8",
    )
    dump(tmp_path, [])
    result = run(tmp_path)
    assert result.returncode == 1
    assert (
        result.stderr
        == "CUADRAO_AUTH_EMAIL_HOOK_ENABLED is read and is not in the settings list.\n"
    )


def test_a_read_name_missing_from_the_list_fails(tmp_path: Path) -> None:
    write(tmp_path, "src/app.py", 'import os\nos.getenv("CUADRAO_DEMO_ENABLED")\n')
    dump(tmp_path, [])
    result = run(tmp_path)
    assert result.returncode == 1
    assert result.stderr == "CUADRAO_DEMO_ENABLED is read and is not in the settings list.\n"


def test_a_web_public_name_missing_from_the_list_fails(tmp_path: Path) -> None:
    folder = "w" + "eb"
    target = tmp_path.joinpath(folder, "lib", "flags.ts")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        "export const on = process.env.NEXT_PUBLIC_DEMO_ENABLED === 'true'\n",
        encoding="utf-8",
    )
    dump(tmp_path, [])
    result = run(tmp_path)
    assert result.returncode == 1
    assert (
        result.stderr == "NEXT_PUBLIC_DEMO_ENABLED is read and is not in the settings list.\n"
    )


def test_a_listed_name_nothing_reads_fails(tmp_path: Path) -> None:
    dump(tmp_path, [setting("CUADRAO_UNUSED")])
    result = run(tmp_path)
    assert result.returncode == 1
    assert result.stderr == "CUADRAO_UNUSED is in the settings list and nothing reads it.\n"


def test_a_switch_without_a_removal_issue_fails(tmp_path: Path) -> None:
    dump(tmp_path, [setting("CUADRAO_DEMO_ENABLED", kind="switch")])
    write(tmp_path, "src/app.py", 'import os\nos.getenv("CUADRAO_DEMO_ENABLED")\n')
    result = run(tmp_path)
    assert result.returncode == 1
    assert result.stderr == "CUADRAO_DEMO_ENABLED is a switch with no removal issue.\n"


def test_reads_and_the_list_must_be_the_same_names(tmp_path: Path) -> None:
    write(tmp_path, "src/app.py", 'import os\nos.getenv("ARGUS_DEMO_ENABLED")\n')
    dump(tmp_path, [setting("CUADRAO_DEMO_ENABLED", kind="switch", removal=True)])
    result = run(tmp_path)
    assert result.returncode == 1
    assert result.stderr == (
        "ARGUS_DEMO_ENABLED is read and is not in the settings list.\n"
        "CUADRAO_DEMO_ENABLED is in the settings list and nothing reads it.\n"
    )


def test_the_tree_matches_the_list() -> None:
    result = subprocess.run(
        [sys.executable, str(CHECKER), "--root", str(ROOT)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        env={key: value for key, value in os.environ.items() if key != "GITHUB_EVENT_PATH"},
    )
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""


def test_the_lint_job_runs_the_check() -> None:
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    steps = workflow["jobs"]["backend-shards"]["steps"]
    matches = [step for step in steps if step.get("name") == "Check the settings list"]
    assert len(matches) == 1
    assert matches[0]["if"] == "matrix.shard == 0"
    assert matches[0]["run"] == "python scripts/ci/check_settings_list.py"
    assert "settings-list" not in workflow["jobs"]
