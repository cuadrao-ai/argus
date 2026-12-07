"""Statements each Business read sends on one Business as it grows to 5, 25
and 100 records of every kind ``tests.business_list_mix.SCALING_KINDS`` names,
and the call sites whose statements grow with the records, written as JSON.
With ``--delay-ms`` every database round trip takes that long more, and the
report adds each read's median milliseconds. ``--only`` measures the reads
whose name holds its text.

Needs a throwaway local Supabase exported as ``ARGUS_DISPOSABLE_DATABASE_URL``
and ``ARGUS_LOCAL_SUPABASE_*``:

    poetry run python -m scripts.qa.statement_scaling temp/statement-scaling.json
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path
from statistics import median

import psycopg
import pytest

from scripts.qa.hot_route_timings import distant  # noqa: F401
from tests import test_business_request_statements_postgres as statements
from tests.business_list_mix import SCALING_KINDS, seed
from tests.business_production_switches import (  # noqa: F401
    production_env,
    production_rig,
)
from tests.business_statement_scaling import SIZES, reads
from tests.test_business_request_statements_postgres import send

pytestmark = statements.pytestmark
people = statements.people
listos_rig = statements.listos_rig
rig = statements.rig

SOURCE = str(Path(__file__).resolve().parents[2] / "src" / "argus") + "/"
#: Frames that carry a statement for its caller.
CARRIERS = ("domain/db_timing.py", "domain/business/transactions.py")
RUNS = 5


def call_site() -> str:
    """The innermost product frames that sent the statement being executed."""

    frame = sys._getframe(2)
    found: list[str] = []
    while frame is not None and len(found) < 3:
        name = frame.f_code.co_filename
        if name.startswith(SOURCE) and not name.endswith(CARRIERS):
            found.append(f"{name.removeprefix(SOURCE)}:{frame.f_lineno}")
        frame = frame.f_back
    return " < ".join(found)


def test_statement_scaling(  # noqa: ANN001
    distant, request, delay_ms: int, report_path: Path, production: bool, sizes: tuple[int, ...], only: str  # noqa: F811
) -> None:
    rig = request.getfixturevalue("production_rig" if production else "rig")
    owner = rig.alice.headers
    counts: dict[str, dict[int, int]] = {}
    millis: dict[str, dict[int, float]] = {}
    sites: dict[str, dict[int, Counter]] = {}
    kinds: dict[str, str] = {}
    execute = psycopg.Cursor.execute
    current: list[Counter | None] = [None]

    def traced(cursor, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
        if current[0] is not None:
            current[0][f"{call_site()} | {' '.join(str(args[0]).split())[:70]}"] += 1
        return execute(cursor, *args, **kwargs)

    for size in sizes:
        distant.delay = 0.0
        kinds.update(
            seed(
                rig,
                rig.alice,
                size - len(kinds),
                first=len(kinds) + 1,
                workers=3,
                kinds=SCALING_KINDS,
            )
        )
        for name, method, path, kwargs in reads(rig, kinds):
            if only not in name:
                continue
            with pytest.MonkeyPatch.context() as patch:
                patch.setattr(psycopg.Cursor, "execute", traced)
                current[0] = Counter()
                sent = send(rig, method, path, headers=owner, **kwargs)
                found, current[0] = current[0], None
            # A route of a feature that is off refuses, and reads nothing.
            assert sent.status == 200 or (sent.status, sent.statements) == (404, 0), (name, sent.body)
            route = re.sub(r" \[.*", "", name)
            counts.setdefault(route, {})[size] = max(
                counts.get(route, {}).get(size, 0), sent.statements
            )
            sites.setdefault(name, {})[size] = found
            if delay_ms:
                distant.delay = delay_ms / 1000
                took = [
                    send(rig, method, path, headers=owner, **kwargs).duration_ms
                    for _ in range(RUNS)
                ]
                distant.delay = 0.0
                millis.setdefault(route, {})[size] = max(
                    millis.get(route, {}).get(size, 0), median(took)
                )

    growing = {
        name: {
            site: {str(size): found[site] for size, found in by_size.items()}
            for site, most in by_size[sizes[-1]].items()
            if most > by_size[min(by_size)][site]
        }
        for name, by_size in sites.items()
    }
    report_path.write_text(
        json.dumps(
            {
                "sizes": list(sizes),
                "switches": "production" if production else "rig",
                "statements": counts,
                "median_ms": millis,
                "delay_ms": delay_ms,
                "growing_call_sites": {k: v for k, v in growing.items() if v},
                "call_sites": {
                    name: dict(by_size[sizes[-1]].most_common())
                    for name, by_size in sites.items()
                    if sizes[-1] in by_size
                },
            },
            indent=1,
        )
    )


class _Run:
    """Hands the report path and the delay to the run as fixtures."""

    def __init__(
        self, path: Path, delay_ms: int, production: bool, sizes: tuple[int, ...], only: str
    ) -> None:
        self.path = path
        self.named = only
        self.delay = delay_ms
        self.switches = production
        self.measured = sizes

    @pytest.fixture
    def only(self) -> str:
        return self.named

    @pytest.fixture
    def production(self) -> bool:
        return self.switches

    @pytest.fixture
    def sizes(self) -> tuple[int, ...]:
        return self.measured

    @pytest.fixture
    def report_path(self) -> Path:
        return self.path

    @pytest.fixture
    def delay_ms(self) -> int:
        return self.delay


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("report", type=Path, help="where the JSON report is written")
    parser.add_argument("--delay-ms", type=int, default=0)
    parser.add_argument(
        "--production",
        action="store_true",
        help="run under the switches of tests.business_production_switches",
    )
    parser.add_argument("--sizes", type=int, nargs="+", default=list(SIZES))
    parser.add_argument("--only", default="", help="measure the reads whose name holds this")
    args = parser.parse_args()
    report = args.report.resolve()
    report.unlink(missing_ok=True)
    code = pytest.main(
        [__file__, "-p", "tests.conftest", "-q", "--no-cov", "-rs"],
        plugins=[_Run(report, args.delay_ms, args.production, tuple(args.sizes), args.only)],
    )
    if code != 0 or not report.exists():
        raise SystemExit(f"no scaling report written (pytest exit code {int(code)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
