"""What building a Business record from a saved read costs, and what it stores.

The record builder is ``DocumentsService._finish_read``: the one place a read
becomes a record, for a web upload and for a WhatsApp file that lands. For
each receipt of ``tests.record_builder_cases`` this counts the builder's
database round trips on the wire and names each one by its statement and the
code that sent it, on the web upload path and as a landing runs the builder
(one transaction on a borrowed connection). ``--db-ms`` is added to every
round trip for the wall times, as a hosted database adds it.

It also writes what the Business then holds: every row the uploads left and
every product read of them, with ids, hashes and instants replaced by the
order they first appear in. ``--compare`` reads two reports and fails unless
both hold the same, to the byte.

Needs a throwaway local Supabase exported as ``ARGUS_DISPOSABLE_DATABASE_URL``
and ``ARGUS_LOCAL_SUPABASE_*``:

    poetry run python -m scripts.qa.record_builder_round_trips temp/builder/base.json
    poetry run python -m scripts.qa.record_builder_round_trips --compare base.json head.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path
from statistics import median
from time import perf_counter
from typing import Any

import pytest

from tests import test_business_list_reads_postgres as list_reads
from tests.record_builder_cases import CASES, upload
from tests.record_builder_support import (
    as_a_landing_builds,
    counting,  # noqa: F401
    differences,
    held,
    timed_builder,
)
from tests.round_trip_support import round_trips

pytestmark = list_reads.pytestmark
people = list_reads.people
listos_rig = list_reads.listos_rig
rig = list_reads.rig

PATHS = ("web", "landing")
RUNS = 5


def _brief(sent: str) -> str:
    """The statements one round trip carried, each cut to its start."""

    return " + ".join(statement[:90] for statement in sent.splitlines())


def _measure(rig, hop, path: str) -> dict[str, Any]:  # noqa: ANN001
    cases = {}
    for case in CASES:
        with as_a_landing_builds(path == "landing"), round_trips(hop) as seen:
            answer = upload(rig, rig.alice, case)
        assert answer.status_code == 200, (case.name, answer.text)
        built = [trip for trip in seen if trip.inside("_finish_read")]
        cases[case.name] = {
            "upload_path_round_trips": len(seen),
            "builder_round_trips": len(built),
            "builder_savepoint_marks": sum(trip.sent.startswith("<savepoint") for trip in built),
            "builder": [{"sent": _brief(trip.sent), "owner": trip.site} for trip in built],
            "builder_by_owner": dict(Counter(trip.stack[0] for trip in built).most_common()),
        }
    return cases


@pytest.mark.parametrize("path", PATHS)
def test_round_trips_and_what_is_held(counting, rig, run, path: str) -> None:  # noqa: ANN001, F811
    run.report["round_trips"][path] = _measure(rig, counting, path)
    run.report["held"][path] = held(rig)


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("attempt", range(RUNS))
def test_wall_time(counting, rig, run, path: str, attempt: int) -> None:  # noqa: ANN001, F811
    if not run.db_ms:
        pytest.skip("no --db-ms")
    counting.delay = run.db_ms / 1000
    for case in CASES:
        with as_a_landing_builds(path == "landing"), timed_builder() as builder:
            started = perf_counter()
            answer = upload(rig, rig.alice, case)
            whole = (perf_counter() - started) * 1000
        assert answer.status_code == 200, (case.name, answer.text)
        took = run.millis.setdefault(path, {}).setdefault(case.name, {"builder": [], "upload_path": []})
        took["builder"].append(sum(builder))
        took["upload_path"].append(whole)
    counting.delay = 0.0


class _Run:
    def __init__(self, db_ms: int) -> None:
        self.db_ms = db_ms
        self.report: dict[str, Any] = {"round_trips": {}, "held": {}}
        self.millis: dict[str, dict[str, dict[str, list[float]]]] = {}

    @pytest.fixture
    def run(self) -> _Run:
        return self

    def written(self) -> dict[str, Any]:
        return {
            **self.report,
            "db_ms": self.db_ms,
            "runs": RUNS if self.db_ms else 0,
            "wall_ms": {
                path: {
                    name: {
                        part: {"median": round(median(took)), "range": [round(min(took)), round(max(took))]}
                        for part, took in parts.items()
                    }
                    for name, parts in cases.items()
                }
                for path, cases in self.millis.items()
            },
        }


def _table(reports: list[dict[str, Any]]) -> str:
    lines = ["path | receipt | builder round trips | savepoint marks | whole upload path"]
    for path in PATHS:
        for case in CASES:
            cells = [report["round_trips"][path][case.name] for report in reports]
            lines.append(
                f"{path} | {case.name} | "
                + " -> ".join(str(c["builder_round_trips"]) for c in cells)
                + " | "
                + " -> ".join(str(c["builder_savepoint_marks"]) for c in cells)
                + " | "
                + " -> ".join(str(c["upload_path_round_trips"]) for c in cells)
            )
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("report", type=Path, nargs="+", help="where the JSON report is written")
    parser.add_argument("--db-ms", type=int, default=0, help="added to every round trip")
    parser.add_argument("--compare", action="store_true", help="compare two written reports")
    args = parser.parse_args()
    if args.compare:
        first, second = (json.loads(path.read_text()) for path in args.report)
        print(_table([first, second]))  # noqa: T201
        found = differences(first.get("held"), second.get("held"))
        for line in found:
            print(line)  # noqa: T201
        print("held: the same" if not found else f"held: {len(found)} differences")  # noqa: T201
        return 1 if found else 0
    if os.environ.get("PYTHONHASHSEED") != "0":
        # A stored list made from a set keeps the same order on every run.
        os.execve(sys.executable, [sys.executable, "-m", __spec__.name, *sys.argv[1:]], {**os.environ, "PYTHONHASHSEED": "0"})
    [report] = (path.resolve() for path in args.report)
    report.unlink(missing_ok=True)
    run = _Run(args.db_ms)
    code = pytest.main([__file__, "-p", "tests.conftest", "-q", "--no-cov", "-rs"], plugins=[run])
    if code != 0:
        raise SystemExit(f"no report written (pytest exit code {int(code)})")
    report.write_text(json.dumps(run.written(), indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
