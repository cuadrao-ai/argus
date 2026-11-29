"""Retired runtime modules stay out of the production import closure."""

from __future__ import annotations

import importlib
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.check_production_dependencies import import_graph, import_paths

ROOT = Path(__file__).resolve().parents[1]
ENTRY_POINTS = ("argus.api.main", "workflows.document_worker")
RETIRED_MODULES = (
    "argus.agent_runtime.capabilities",
    "argus.agent_runtime.capabilities.contract",
    "argus.agent_runtime.profile",
    "argus.agent_runtime.profile.response_profile",
    "argus.agent_runtime.substage_events",
)


def test_production_entry_points_import_without_retired_runtime() -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import argus.api.main; import workflows.document_worker",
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

    state_source = (ROOT / "src/argus/api/state.py").read_text(encoding="utf-8")
    assert "argus.agent_runtime." not in state_source
    for module in RETIRED_MODULES:
        assert module not in state_source
        with pytest.raises(ModuleNotFoundError):
            importlib.import_module(module)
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
