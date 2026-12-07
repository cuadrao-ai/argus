"""Measure the Business read baseline on synthetic data in a disposable local Supabase."""

from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timedelta, timezone
from math import ceil
from pathlib import Path
from statistics import median
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import psycopg
import pytest
from faker import Faker
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from tests.business_list_mix import seed
from tests.business_production_switches import (  # noqa: F401
    production_env,
    production_rig,
)
from tests.test_business_request_statements_postgres import (
    listos_rig,  # noqa: F401
    people,  # noqa: F401
    rig,  # noqa: F401
    send,
)
from tests.test_business_scope_switch_routes_postgres import API

SIZES = (1_000, 5_000, 10_000, 20_000)
QUERY = "Caribe"
STAMP = datetime(2026, 11, 30, 12, tzinfo=timezone.utc)
LOCAL = {"127.0.0.1", "localhost", "::1"}
JSON_COLUMNS = {
    "actor",
    "batch",
    "command",
    "details",
    "draft",
    "outcome",
    "resolution",
    "attention_detail",
    "preparation_job",
    "preparation_binding",
}


def require_isolated_local() -> None:
    """Refuse hosted, standard dev, QA, or an accidentally inherited endpoint."""

    dsn = urlsplit(os.environ["ARGUS_DISPOSABLE_DATABASE_URL"])
    api = urlsplit(os.environ["ARGUS_LOCAL_SUPABASE_URL"])
    if (
        dsn.scheme not in ("postgres", "postgresql")
        or api.scheme != "http"
        or dsn.hostname not in LOCAL
        or api.hostname not in LOCAL
        or dsn.port not in (54432, 54532)
        or api.port != dsn.port - 1
    ):
        raise SystemExit(
            "Use your own disposable Supabase in the +100 or +200 port block."
        )


def rows(db: psycopg.Connection, table: str, column: str, value: UUID) -> list[dict]:
    return db.execute(
        sql.SQL("select * from public.{} where {}=%s").format(
            sql.Identifier(table), sql.Identifier(column)
        ),
        (value,),
    ).fetchall()


def template(db: psycopg.Connection, receipt: str) -> list[tuple[str, dict]]:
    """Read one real upload/approval's source-of-truth rows, not its search projection."""

    connection = UUID(receipt)
    [source] = rows(db, "business_sources", "connection_id", connection)
    [link] = rows(db, "business_draft_sources", "source_id", source["id"])
    [event] = rows(db, "financial_import_events", "id", link["draft_id"])
    activity = event["activity_id"]
    [membership] = rows(db, "financial_activity_memberships", "activity_id", activity)
    record = membership["record_id"]
    ledger = db.execute(
        """select * from public.business_action_receipts where space_id=%s and
        (command->>'draft_id'=%s or outcome::text like %s) order by created_at""",
        (source["space_id"], str(event["id"]), f"%{receipt}%"),
    ).fetchall()
    assert ledger, "Approval should leave at least one Activity row"
    tables = (
        ("financial_source_connections", "id", connection),
        ("financial_document_extractions", "connection_id", connection),
        ("financial_records", "id", record),
        ("financial_record_revisions", "record_id", record),
        ("financial_activity_groups", "id", activity),
        ("financial_activity_revisions", "activity_id", activity),
        ("financial_activity_memberships", "activity_id", activity),
    )
    return [
        (table, row)
        for table, key, value in tables
        for row in rows(db, table, key, value)
    ] + [
        ("financial_import_events", event),
        ("business_sources", source),
        ("business_draft_sources", link),
        *(("business_action_receipts", row) for row in ledger),
    ]


def insert_shape(db: psycopg.Connection, table: str, original: dict) -> list[str]:
    generated = {
        row["column_name"]
        for row in db.execute(
            """select column_name from information_schema.columns
            where table_schema='public' and table_name=%s and is_generated <> 'NEVER'""",
            (table,),
        )
    }
    return [column for column in original if column not in generated]


def retarget(value: Any, ids: dict[UUID, UUID], title: str, index: int) -> Any:  # noqa: ANN401
    if isinstance(value, str):
        for old, new in ids.items():
            value = value.replace(str(old), str(new))
        return value.replace("FERRETERIA 1", title).replace(
            "B0100000001", f"B01{index + 1:08}"
        )
    if isinstance(value, dict):
        return {key: retarget(item, ids, title, index) for key, item in value.items()}
    if isinstance(value, list):
        return [retarget(item, ids, title, index) for item in value]
    return ids.get(value, value) if isinstance(value, UUID) else value


def add_receipts(
    db: psycopg.Connection,
    originals: list[tuple[str, dict]],
    start: int,
    stop: int,
    fake: Faker,
) -> None:
    """Retarget link IDs together; DB triggers maintain the real search index."""

    distinct = {
        row["id"]
        for table, row in originals
        if "id" in row and table != "business_action_receipts"
    }
    columns = {table: insert_shape(db, table, row) for table, row in originals}
    statements = {
        table: sql.SQL("insert into public.{} ({}) values ({})").format(
            sql.Identifier(table),
            sql.SQL(",").join(map(sql.Identifier, names)),
            sql.SQL(",").join([sql.Placeholder()] * len(names)),
        )
        for table, names in columns.items()
    }
    with db.pipeline() as pipe, db.cursor() as cursor:
        for index in range(start, stop):
            ids = {value: uuid4() for value in distinct}
            stamp = STAMP - timedelta(seconds=index)
            title = f"{fake.company()} {QUERY if index % 5 == 0 else 'Local'}"
            for table, row in originals:
                copy = {
                    key: retarget(row[key], ids, title, index) for key in columns[table]
                }
                for key in {
                    "created_at",
                    "updated_at",
                    "recorded_at",
                    "received_at",
                } & copy.keys():
                    copy[key] = stamp
                if table == "financial_source_connections":
                    copy["external_ref"] = f"business-read-baseline-{index}"
                if table == "financial_import_events":
                    copy["accept_key"] = f"baseline-{copy['id']}"
                if table == "financial_document_extractions":
                    copy.update(preparation_binding=None, preparation_job=None)
                if table == "business_action_receipts":
                    copy["idempotency_key"] = str(uuid4())
                cursor.execute(
                    statements[table],
                    [
                        Jsonb(value)
                        if value is not None and key in JSON_COLUMNS
                        else value
                        for key, value in copy.items()
                    ],
                )
            if index % 500 == 0:
                pipe.sync()


def _result(world, name: str, method: str, path: str, kwargs: dict, samples: int) -> dict:  # noqa: ANN001
    def request():
        return send(
            world,
            method,
            path,
            headers=kwargs.get("headers", world.alice.headers),
            **{k: v for k, v in kwargs.items() if k != "headers"},
        )

    for _ in range(5):
        request()
    found = [request() for _ in range(samples)]
    statuses = {answer.status for answer in found}
    assert len(statuses) == 1, (name, statuses)
    status = found[0].status
    body = found[0].body or {}
    code = body.get("code")
    allowed = status == (304 if name == "Change check" else 200)
    assert allowed or (name == "Registros" and code == "business_report_too_large"), (
        name,
        status,
        code,
    )
    if status == 200:
        assert body.get("items") or body.get("groups") or body.get("rows"), (
            name,
            list(body),
        )
    duration = sorted(answer.duration_ms for answer in found)
    return {
        "n": len(found),
        "status": status,
        "code": code,
        "p50_ms": median(duration),
        "p95_ms": duration[ceil(0.95 * len(duration)) - 1],
        "sql_min": min(answer.statements for answer in found),
        "sql_max": max(answer.statements for answer in found),
    }


def test_baseline(production_rig, benchmark_settings, size: int) -> None:  # noqa: ANN001, F811
    world = production_rig
    output, samples, wide_list_samples = benchmark_settings
    (receipt,) = seed(
        world, world.alice, 1, kinds=(("accepted", lambda i, d: {}, ("approve",)),)
    )
    fake = Faker("es")
    fake.seed_instance(2624)
    with psycopg.connect(
        os.environ["ARGUS_DISPOSABLE_DATABASE_URL"], row_factory=dict_row
    ) as db:
        add_receipts(db, template(db, receipt), 1, size, fake)
        [totals] = db.execute(
            """select
              (select count(*) from public.financial_source_connections where owner_space_id=%s) as documents,
              (select count(*) from public.financial_records where owner_space_id=%s) as records
            """,
            (world.alice.space_id, world.alice.space_id),
        ).fetchall()
        assert totals == {"documents": size, "records": size}, totals

    snapshot = world.client.get(f"{API}/business/receipts", headers=world.alice.headers)
    assert snapshot.status_code == 200 and snapshot.headers.get(
        "etag"
    ), snapshot.status_code
    reads = (
        ("Bandeja", "GET", "/business/receipts", {"params": {"view": "all"}}),
        ("Actividad", "GET", "/business/activity", {"params": {"limit": 25}}),
        (
            "Actividad filter",
            "GET",
            "/business/activity",
            {"params": {"limit": 25, "q": QUERY}},
        ),
        ("Registros", "POST", "/business/reports/query", {"json": {}}),
        ("Grouped search", "GET", "/business/search", {"params": {"q": QUERY}}),
        (
            "Change check",
            "GET",
            "/business/receipts",
            {
                "headers": {
                    **world.alice.headers,
                    "If-None-Match": snapshot.headers["etag"],
                },
            },
        ),
    )
    measured = {
        name: _result(
            world,
            name,
            method,
            path,
            kwargs,
            min(samples, wide_list_samples)
            if size >= 5_000 and name == "Bandeja"
            else samples,
        )
        for name, method, path, kwargs in reads
    }
    results = json.loads(output.read_text()) if output.exists() else {}
    results[str(size)] = measured
    output.write_text(json.dumps(results, indent=2) + "\n")
    print(f"{size}: {json.dumps(measured)}", flush=True)


class _Run:
    def __init__(
        self, path: Path, sizes: tuple[int, ...], samples: int, wide_list_samples: int
    ) -> None:
        self.settings = path, samples, wide_list_samples
        self.sizes = sizes

    def pytest_generate_tests(self, metafunc: pytest.Metafunc) -> None:
        if "size" in metafunc.fixturenames:
            metafunc.parametrize("size", self.sizes)

    @pytest.fixture
    def benchmark_settings(self) -> tuple[Path, int, int]:
        return self.settings


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="untracked local output file")
    parser.add_argument("--sizes", type=int, nargs="+", default=SIZES)
    parser.add_argument("--samples", type=int, default=30)
    args = parser.parse_args()
    parser.add_argument(
        "--wide-list-samples",
        type=int,
        default=15,
        help="cap the samples for the unpaged Bandeja ≥5k (p95 is max if n<20)",
    )
    if min(args.samples, args.wide_list_samples) < 1 or min(args.sizes) < 10:
        parser.error("at least one sample and at least ten records at every size")
    require_isolated_local()
    report = args.report.resolve()
    report.unlink(missing_ok=True)
    code = pytest.main(
        [__file__, "-p", "tests.conftest", "-s", "-q", "--no-cov"],
        plugins=[
            _Run(
                report,
                tuple(sorted(set(args.sizes))),
                args.samples,
                args.wide_list_samples,
            )
        ],
    )
    if code or not report.exists():
        raise SystemExit(f"no successful baseline (pytest exit code {int(code)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
