"""Over HTTP, on the real app, Auth and Postgres: the hottest Business routes
send at most a fixed number of statements, counted by the counter the access
log reports as ``db_queries``, and answer with the same fields and values as
before, on a Business of 45 receipts in every state the Bandeja knows."""

from __future__ import annotations

import json
import os
import re
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from typing import Any, NamedTuple
from uuid import uuid4

import pytest
from loguru import logger

from tests import business_list_mix
from tests import test_business_list_reads_postgres as list_reads
from tests.business_accept_support import accepting
from tests.business_list_mix import EARLIER_KEY, KINDS, MONTH, MONTH_KEY, _read, seed
from tests.test_business_reading_setting_postgres import _upload as mix_upload
from tests.test_business_scope_switch_routes_postgres import API

pytestmark = list_reads.pytestmark
people = list_reads.people
listos_rig = list_reads.listos_rig
rig = list_reads.rig

#: The most statements each route may send on the seeded Business. Before
#: they were cut: detail 77, list 86, overview 103, mark_seen 101, review 69,
#: approve 247, delete 117, upload 90. Before each request read each fact
#: once: detail 41, list 49, overview 62, mark_seen 42, review 64, approve 198,
#: delete 78, upload 63.
CEILINGS = {
    "detail": 34,
    "list": 36,
    "overview": 43,
    "mark_seen": 40,
    "review": 60,
    "approve": 193,
    "delete": 66,
    "upload": 58,
}
_ACCESS = re.compile(r"status=(\d+) duration_ms=(\d+) .* db_queries=(\d+)")


class Sent(NamedTuple):
    status: int
    body: Any
    statements: int
    duration_ms: int


@contextmanager
def access_lines():
    """The access lines the app logs meanwhile, one per request."""

    lines: list[str] = []
    sink = logger.add(
        lines.append,
        filter=lambda record: record["message"].startswith("request method="),
        format="{message}",
    )
    try:
        yield lines
    finally:
        logger.remove(sink)


def counted(line: str) -> tuple[int, int]:
    found = _ACCESS.search(line)
    assert found, line
    return int(found.group(3)), int(found.group(2))


def send(rig, method: str, path: str, **kwargs) -> Sent:  # noqa: ANN001, ANN003
    with access_lines() as lines:
        answer = rig.client.request(method, f"{API}{path}", **kwargs)
    [line] = lines
    statements, duration = counted(line)
    body = answer.json() if answer.content else None
    return Sent(answer.status_code, body, statements, duration)


def written(rig) -> dict:  # noqa: ANN001
    return {**rig.alice.headers, "Idempotency-Key": str(uuid4())}


def dossier(rig, receipt_id: str) -> dict:  # noqa: ANN001
    detail = send(rig, "GET", f"/business/receipts/{receipt_id}", headers=rig.alice.headers)
    found = send(
        rig, "GET", f"/business/drafts/{detail.body['draft_id']}/dossier", headers=rig.alice.headers
    )
    assert found.status == 200, found.body
    return found.body


def upload(rig, index: int) -> Sent:  # noqa: ANN001
    """One more receipt through the product upload, read by the stub."""

    answers = []

    def kept(world, content: bytes):  # noqa: ANN001, ANN202
        answers.append(mix_upload(world, content))
        return answers[-1]

    with access_lines() as lines, pytest.MonkeyPatch.context() as patch:
        patch.setattr(business_list_mix, "_upload", kept)
        _read(rig, rig.alice, index, lambda i, d: {})
    [line] = [line for line in lines if "method=POST route=/api/v1/business/receipts " in line]
    statements, duration = counted(line)
    [answer] = answers
    return Sent(answer.status_code, answer.json(), statements, duration)


def first_of_each_kind(kinds: dict[str, str]) -> dict[str, list[str]]:
    by_kind: dict[str, list[str]] = {}
    for receipt_id, kind in kinds.items():
        by_kind.setdefault(kind, []).append(receipt_id)
    return by_kind


DETAIL_FIELDS = (
    "title",
    "status",
    "attention",
    "error_code",
    "read_pending",
    "preparable",
    "enterable",
    "document_type",
    "document_type_editable",
    "personal_editable",
    "delete_available",
    "restore_available",
    "merchant",
    "occurred_on",
    "amount",
    "currency",
    "fiscal_known",
    "fiscal_value",
    "missing_fields",
    "channel",
    "email_original",
    "version",
    "due_on",
    "preview_media_type",
    "replayed",
    "bandeja",
)


def detail_facts(body: dict) -> dict:
    group = body["bandeja_group"]
    return {
        **{field: body.get(field) for field in DETAIL_FIELDS},
        "group": (group["group"], group["reason"], group["label"], group["version"]),
        "group_names_its_draft": group["draft_id"] == body["draft_id"],
        "activity": (body["activity"]["state"], body["activity"]["unread"]),
        "deleted": bool(body["deleted"]),
        "has_expense": bool(body["expense_id"]),
        "capabilities": sorted(body["record_context"]["capabilities"]),
        "space_name": body["record_context"]["space_name"].startswith("Negocio de "),
        "evidence_total": (body["evidence"] or {}).get("total"),
        "sent_by": body["sent_by"]["kind"],
    }


def row_facts(rows: list[dict], kind_of: dict[str, str]) -> list[tuple]:
    return sorted(
        (
            kind_of.get(row["id"], "new"),
            row["status"],
            row["bandeja_group"]["group"],
            row["bandeja_group"]["reason"],
            row["activity"]["state"],
            row["activity"]["unread"],
            row["delete_available"],
            row["restore_available"],
        )
        for row in rows
    )


def dossier_facts(body: dict) -> dict:
    group = body["bandeja_group"]
    return {
        "version": body["version"],
        "title": body["title"],
        "counterparty": (
            body["facts"]["counterparty"]["state"],
            body["facts"]["counterparty"].get("value"),
            body["facts"]["counterparty"].get("origin"),
        ),
        "group": (group["group"], group["reason"]),
        "listo_gaps": body["listo_gaps"],
        "approval": (
            (body.get("approval_result") or {}).get("status"),
            (body.get("approval_result") or {}).get("reviewed_version"),
        ),
        "delete_available": body.get("delete_available"),
        "restore_available": body.get("restore_available"),
    }


def walk(rig) -> tuple[dict, Counter]:  # noqa: ANN001
    """The hot routes on one seeded Business, in the order a person meets
    them: each answer's facts, and the most statements each route sent."""

    kinds = seed(rig, rig.alice, 3 * len(KINDS), workers=3)
    by_kind = first_of_each_kind(kinds)
    kind_of = {receipt_id: f"{kind}{n}" for kind, ids in by_kind.items() for n, receipt_id in enumerate(ids)}
    owner = rig.alice.headers
    most: Counter = Counter()
    facts: dict[str, Any] = {}

    def note(route: str, sent: Sent, status: int = 200) -> Any:
        assert sent.status == status, (route, sent.body)
        most[route] = max(most[route], sent.statements)
        return sent.body

    cursors = {}
    facts["detail"] = {}
    for kind, ids in by_kind.items():
        body = note("detail", send(rig, "GET", f"/business/receipts/{ids[0]}", headers=owner))
        facts["detail"][kind] = detail_facts(body)
        cursors[kind] = body["activity"]["completion_cursor"]
    for view in ("inbox", "all"):
        body = note("list", send(rig, "GET", "/business/receipts", params={"view": view}, headers=owner))
        facts[f"list_{view}"] = {"counts": body["activity"], "rows": row_facts(body["items"], kind_of)}
    body = note("overview", send(rig, "GET", "/business/overview", params=MONTH, headers=owner))
    facts["overview"] = {
        field: body[field]
        for field in (
            "totals",
            "fiscal_totals",
            "without_fiscal_totals",
            "ready_to_review_count",
            "bandeja_listo_count",
            "bandeja_attention_count",
            "por_igualar_count",
            "outside_period_count",
            "outside_period_latest_on",
        )
    }
    facts["mark_seen"] = {}
    for kind, ids in by_kind.items():
        body = note(
            "mark_seen",
            send(
                rig,
                "POST",
                f"/business/receipts/{ids[0]}/read",
                json={"completion_cursor": cursors[kind] or "0" * 64},
                headers=owner,
            ),
        )
        facts["mark_seen"][kind] = (
            body["state"],
            body["unread"],
            body["completion_cursor"] == cursors[kind],
        )
    body = note("list", send(rig, "GET", "/business/receipts", params={"view": "all"}, headers=owner))
    facts["list_after_seen"] = body["activity"]

    reviewed = dossier(rig, by_kind["purchase"][1])
    body = note(
        "review",
        send(
            rig,
            "PATCH",
            f"/business/drafts/{reviewed['draft_id']}/review",
            json={
                "version": reviewed["version"],
                "facts": {"counterparty": {"state": "known", "value": "FERRETERIA REVISADA"}},
            },
            headers=written(rig),
        ),
    )
    facts["review"] = dossier_facts(body)
    approved = dossier(rig, by_kind["usd"][1])
    body = note(
        "approve",
        send(
            rig,
            "POST",
            f"/business/drafts/{approved['draft_id']}/approve",
            json=accepting(approved, approved["approval_action"]),
            headers=written(rig),
        ),
    )
    facts["approve"] = {**dossier_facts(body), "inbox_counts": body["inbox_counts"]}
    deleted = dossier(rig, by_kind["purchase"][2])
    body = note(
        "delete",
        send(rig, "POST", f"/business/drafts/{deleted['draft_id']}/delete", headers=written(rig)),
    )
    facts["delete"] = {
        "deleted": body["deleted"],
        "inbox_counts": body["inbox_counts"],
        "purge_at": body.get("purge_at") is not None,
        "registros_count": body.get("registros_count"),
    }
    body = note("upload", upload(rig, 900))
    facts["upload"] = {
        **{field: body.get(field) for field in DETAIL_FIELDS},
        "group": (body["bandeja_group"]["group"], body["bandeja_group"]["reason"]),
        "activity": (body["activity"]["state"], body["activity"]["unread"]),
    }
    return facts, most


#: The facts every route answered with before its statements were cut, on
#: this seeded Business. Rewrite them only for a change of answer that is
#: meant: ``CUADRAO_CAPTURE_HOT_ROUTE_FACTS=1`` writes what the routes answer now.
FACTS = Path(__file__).parent / "business" / "fixtures" / "hot_route_facts.json"


def test_hot_routes_answer_as_before_within_their_statement_ceilings(rig) -> None:  # noqa: ANN001
    facts, most = walk(rig)
    found = json.loads(
        json.dumps(facts)
        .replace(f'"{MONTH_KEY}-', '"<month>-')
        .replace(f'"{EARLIER_KEY}-', '"<earlier-month>-')
    )
    if os.getenv("CUADRAO_CAPTURE_HOT_ROUTE_FACTS"):
        FACTS.write_text(json.dumps(found, indent=1, sort_keys=True) + "\n")
    expected = json.loads(FACTS.read_text())
    for route in expected:
        assert found[route] == expected[route], route
    assert set(found) == set(expected)
    assert {route: most[route] for route in CEILINGS} == {
        route: min(most[route], ceiling) for route, ceiling in CEILINGS.items()
    }
