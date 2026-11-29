"""Keep balancing weights tied to complete measured test executions."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.ci.update_shard_timings import generate

ROOT = Path(__file__).resolve().parents[1]
NODES = [
    "tests/test_a.py::test_a[one]",
    "tests/test_a.py::test_a[two]",
    "tests/test_b.py::test_b",
]


def inventory(nodes: list[str] = NODES, index: int = 0, count: int = 1) -> dict:
    return {
        "full_nodeids": NODES,
        "shard_index": index,
        "shard_count": count,
        "nodeids": nodes,
        "exitstatus": 0,
        "collection_errors": 0,
        "deselected": [],
        "reports": [
            {
                "nodeid": node,
                "phase": phase,
                "outcome": "passed",
                "duration_seconds": seconds,
            }
            for node in nodes
            for phase, seconds in [("setup", 1), ("call", 2), ("teardown", 3)]
        ],
    }


def test_weights_include_setup_call_and_teardown_for_every_test() -> None:
    assert generate([inventory()]) == {"tests/test_a.py": 12, "tests/test_b.py": 6}


def test_weights_sum_every_shard_of_one_run() -> None:
    shards = [inventory(NODES[:2], 0, 2), inventory(NODES[2:], 1, 2)]
    assert generate(shards) == {"tests/test_a.py": 12, "tests/test_b.py": 6}
    with pytest.raises(ValueError):
        generate(shards[:1])


@pytest.mark.parametrize("name", ["backend", "postgres"])
def test_committed_weights_name_only_existing_test_files(name: str) -> None:
    weights = json.loads(
        (ROOT / f"scripts/ci/timings/{name}.generated.json").read_text(encoding="utf-8")
    )
    assert [path for path in weights if not (ROOT / path).is_file()] == []


@pytest.mark.parametrize(
    "field,value",
    [("exitstatus", 1), ("collection_errors", 1), ("deselected", ["outside"])],
)
def test_incomplete_runs_cannot_become_balancing_evidence(
    field: str, value: object
) -> None:
    evidence = inventory()
    evidence[field] = value
    with pytest.raises(ValueError):
        generate([evidence])


def test_database_weights_require_all_tests_passed() -> None:
    evidence = inventory()
    evidence["reports"][1]["outcome"] = "skipped"
    generate([evidence])
    with pytest.raises(ValueError):
        generate([evidence], require_passed=True)
