"""The settings list agrees with the names code reads, and new switches need a label."""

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


def git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def init_repo(repo: Path) -> str:
    git(repo, "init", "-q")
    git(repo, "config", "user.email", "dev@example.com")
    git(repo, "config", "user.name", "Dev")
    git(repo, "config", "commit.gpgsign", "false")
    (repo / "README.md").write_text("base\n", encoding="utf-8")
    git(repo, "add", "README.md")
    git(repo, "commit", "-q", "-m", "base")
    return git(repo, "rev-parse", "HEAD")


def write(repo: Path, path: str, text: str) -> None:
    target = repo / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


def setting(name: str, *, kind: str = "limit", production: bool = True, removal: bool = False) -> dict:
    item: dict = {
        "name": name,
        "kind": kind,
        "staging": {"rule": "value", "value": "false"},
    }
    if production:
        item["production"] = {"rule": "value", "value": "false"}
    if removal:
        item["removal_issue"] = 1803
    return item


def dump(repo: Path, settings: list[dict]) -> None:
    write(repo, "scripts/ops/settings_list.json", json.dumps({"version": 1, "settings": settings}))


def run(
    repo: Path,
    *,
    base_list: Path | None = None,
    event: dict | None = None,
    base_sha: str = "",
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.pop("GITHUB_EVENT_PATH", None)
    env.pop("PR_BASE_SHA", None)
    if event is not None:
        path = repo / "event.json"
        path.write_text(json.dumps(event), encoding="utf-8")
        env["GITHUB_EVENT_PATH"] = str(path)
    if base_sha:
        env["PR_BASE_SHA"] = base_sha
    command = [sys.executable, str(CHECKER), "--root", str(repo)]
    if base_list is not None:
        command.extend(["--base-list", str(base_list)])
    return subprocess.run(command, cwd=repo, capture_output=True, text=True, env=env)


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


def test_a_switch_without_a_production_rule_fails(tmp_path: Path) -> None:
    dump(tmp_path, [setting("CUADRAO_DEMO_ENABLED", kind="switch", production=False, removal=True)])
    write(tmp_path, "src/app.py", 'import os\nos.getenv("CUADRAO_DEMO_ENABLED")\n')
    result = run(tmp_path)
    assert result.returncode == 1
    assert result.stderr == "CUADRAO_DEMO_ENABLED is a switch with no production rule.\n"


def test_a_switch_without_a_removal_issue_fails(tmp_path: Path) -> None:
    dump(tmp_path, [setting("CUADRAO_DEMO_ENABLED", kind="switch", removal=False)])
    write(tmp_path, "src/app.py", 'import os\nos.getenv("CUADRAO_DEMO_ENABLED")\n')
    result = run(tmp_path)
    assert result.returncode == 1
    assert result.stderr == "CUADRAO_DEMO_ENABLED is a switch with no removal issue.\n"


def test_switch_count_rise_without_the_label_fails(tmp_path: Path) -> None:
    write(
        tmp_path,
        "src/app.py",
        'import os\nos.getenv("CUADRAO_ONE_ENABLED")\nos.getenv("CUADRAO_TWO_ENABLED")\n',
    )
    dump(
        tmp_path,
        [
            setting("CUADRAO_ONE_ENABLED", kind="switch", removal=True),
            setting("CUADRAO_TWO_ENABLED", kind="switch", removal=True),
        ],
    )
    base = tmp_path / "base.json"
    base.write_text(
        json.dumps(
            {"version": 1, "settings": [setting("CUADRAO_ONE_ENABLED", kind="switch", removal=True)]}
        ),
        encoding="utf-8",
    )
    result = run(
        tmp_path,
        base_list=base,
        event={"pull_request": {"labels": []}},
    )
    assert result.returncode == 1
    assert result.stderr == "Switch count rose from 1 to 2 without the new-flag label.\n"


def test_switch_count_rise_with_the_label_passes(tmp_path: Path) -> None:
    write(
        tmp_path,
        "src/app.py",
        'import os\nos.getenv("CUADRAO_ONE_ENABLED")\nos.getenv("CUADRAO_TWO_ENABLED")\n',
    )
    dump(
        tmp_path,
        [
            setting("CUADRAO_ONE_ENABLED", kind="switch", removal=True),
            setting("CUADRAO_TWO_ENABLED", kind="switch", removal=True),
        ],
    )
    base = tmp_path / "base.json"
    base.write_text(
        json.dumps(
            {"version": 1, "settings": [setting("CUADRAO_ONE_ENABLED", kind="switch", removal=True)]}
        ),
        encoding="utf-8",
    )
    result = run(
        tmp_path,
        base_list=base,
        event={"pull_request": {"labels": [{"name": "new-flag"}]}},
    )
    assert result.returncode == 0
    assert result.stderr == ""


def test_a_switch_on_in_both_environments_warns_and_passes(tmp_path: Path) -> None:
    item = setting("CUADRAO_DEMO_ENABLED", kind="switch", removal=True)
    item["staging"] = {"rule": "value", "value": "true"}
    item["production"] = {"rule": "value", "value": "true"}
    dump(tmp_path, [item])
    write(tmp_path, "src/app.py", 'import os\nos.getenv("CUADRAO_DEMO_ENABLED")\n')
    result = run(tmp_path)
    assert result.returncode == 0
    assert result.stderr == ""
    assert result.stdout == (
        "::warning::CUADRAO_DEMO_ENABLED is on in staging and production. "
        "Its removal issue should delete it.\n"
    )


def test_an_unread_primary_fails_when_only_its_alias_is_read(tmp_path: Path) -> None:
    write(tmp_path, "src/app.py", 'import os\nos.getenv("ARGUS_DEMO_ENABLED")\n')
    item = setting("CUADRAO_DEMO_ENABLED", kind="switch", removal=True)
    item["aliases"] = ["ARGUS_DEMO_ENABLED"]
    dump(tmp_path, [item])
    result = run(tmp_path)
    assert result.returncode == 1
    assert result.stderr == "CUADRAO_DEMO_ENABLED is in the settings list and nothing reads it.\n"


def test_introducing_the_list_is_not_a_switch_increase(tmp_path: Path) -> None:
    base = init_repo(tmp_path)
    write(tmp_path, "src/app.py", 'import os\nos.getenv("CUADRAO_DEMO_ENABLED")\n')
    dump(tmp_path, [setting("CUADRAO_DEMO_ENABLED", kind="switch", removal=True)])
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-q", "-m", "list")
    result = run(
        tmp_path,
        event={"pull_request": {"labels": []}},
        base_sha=base,
    )
    assert result.returncode == 0
    assert result.stderr == ""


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
