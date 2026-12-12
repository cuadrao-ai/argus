"""Retired runtime modules stay out of the production import closure."""

from __future__ import annotations

import importlib
import subprocess
import sys
from pathlib import Path

from scripts.check_production_dependencies import ENTRY_POINTS, import_graph, import_paths

ROOT = Path(__file__).resolve().parents[1]


def test_production_entry_points_import_without_retired_runtime() -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import importlib, sys; [importlib.import_module(name) for name in sys.argv[1:]]",
            *ENTRY_POINTS,
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr

    graph, _uses = import_graph(ROOT)
    for entry in ENTRY_POINTS:
        reached = [
            name
            for name in import_paths(graph, entry)
            if name == "argus.agent_runtime" or name.startswith("argus.agent_runtime.")
        ]
        assert reached == []

    assert not list((ROOT / "src/argus/agent_runtime").rglob("*.py"))
    assert not (ROOT / "tests/agent_runtime").exists()


DELETED_PATHS = (
    ".agent/interpreter_prompt_fingerprint.json",
    ".github/workflows/agent-runtime-regression.yml",
    "tests/evals/README.md",
    "tests/evals/business_cases",
    "tests/evals/business_eval.py",
    "tests/evals/business_invariants.py",
    "tests/evals/business_variety.py",
    "tests/evals/business_variety_cases",
    "tests/evals/test_business_invariants.py",
    "tests/evals/test_business_variety.py",
    "tests/test_interpreter_prompt_freeze.py",
)
DELETED_MODULES = (
    "tests.evals.business_eval",
    "tests.evals.business_invariants",
    "tests.evals.business_variety",
)
_AGENT_GUIDE_NEEDLES = (
    "test_interpreter_prompt_freeze.py",
    "interpreter_prompt_fingerprint.json",
    "tests/agent_runtime",
    "agent_runtime/business",
)


def test_prompt_freeze_and_business_eval_harness_are_gone() -> None:
    present = [relative for relative in DELETED_PATHS if (ROOT / relative).exists()]
    for module in DELETED_MODULES:
        try:
            importlib.import_module(module)
        except ModuleNotFoundError:
            continue
        present.append(module)
    agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    present.extend(
        f"AGENTS.md:{needle}"
        for needle in _AGENT_GUIDE_NEEDLES
        if needle in agents
    )
    assert present == []
