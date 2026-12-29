"""The duplicate check asks the store for the receipts dated like the one it
checks. That names the same receipts as checking every one, as long as each
draft stores its date in the form the rule compares, which every writer of a
draft is held to here."""

from __future__ import annotations

import ast
import re
from datetime import date, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from argus.domain.business.contracts.facts import BusinessResolution
from argus.domain.business.duplicates import DUPLICATE_FIELDS, event_key
from argus.domain.ingestion.reconcile.store import InMemoryImportStore, _MemoryTx
from argus.domain.owner_scope import PERSONAL, BusinessSpace

from tests.business import duplicate_history as receipts

ROOT = Path(__file__).resolve().parents[2]
OWNER, CONNECTION, ELSEWHERE = (str(uuid4()) for _ in range(3))
SCOPE = BusinessSpace(str(uuid4()))
EVENT_WRITE = re.compile(
    r'\b(?:update|insert\s+into|merge\s+into)\s+(?:only\s+)?"?(?:public"?\.)?"?financial_import_events\b',
    re.IGNORECASE,
)


def _stored(day: object) -> dict:
    """A draft as a writer stores it, given ``day`` in one of the forms the
    contract reads."""

    source = [str(uuid4())]
    read = {"counterparty": "Colmado", "amount": "250.50", "currency": "DOP", "occurred_on": day}
    facts = {
        name: {"state": "known", "value": value, "origin": "extracted", "source_ids": source}
        for name, value in read.items()
    }
    return BusinessResolution.model_validate({"facts": facts}).model_dump(mode="json")


@pytest.mark.parametrize(
    "written",
    [
        str,
        lambda day: day,
        lambda day: f"{day}T00:00:00",
        lambda day: datetime(day.year, day.month, day.day),
    ],
    ids=["its text", "a date", "a time at midnight", "a datetime"],
)
def test_a_draft_stores_its_date_as_the_rule_compares_it(faker, written):  # noqa: ANN001
    days = [date(1, 1, 1), date(999, 12, 31), date(9999, 12, 31)]
    days += [faker.date_object() for _ in range(40)]
    for day in days:
        draft = _stored(written(day))
        stored = draft["facts"]["occurred_on"]["value"]
        event = receipts._event(OWNER, str(uuid4()), "open", {"business": draft}, 0, None)
        compared = event_key(event, lambda _: [])[DUPLICATE_FIELDS.index("occurred_on")]
        assert stored == compared == day.isoformat()


def _draft_writes(tree: ast.AST) -> list[str]:
    """What a ``business`` key is given: stored by subscript, or spelled in a
    dict that becomes a ``resolution``."""

    written = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            written += [
                ast.unparse(node.value)
                for target in node.targets
                if isinstance(target, ast.Subscript)
                and isinstance(target.slice, ast.Constant)
                and target.slice.value == "business"
            ]
        named = (
            node.value
            if isinstance(node, ast.keyword) and node.arg == "resolution"
            else node.value
            if isinstance(node, ast.Assign | ast.AnnAssign)
            and node.value is not None
            and "resolution" in ast.unparse(node.targets if isinstance(node, ast.Assign) else node.target)
            else None
        )
        for built in ast.walk(named) if named is not None else ():
            if isinstance(built, ast.Dict):
                written += [
                    ast.unparse(value)
                    for key, value in zip(built.keys, built.values, strict=True)
                    if isinstance(key, ast.Constant) and key.value == "business"
                ]
    return written


def test_every_writer_of_a_draft_stores_the_contract_json():
    """A draft reaches the database three ways, and each stores what the
    contract writes: two write its JSON, and one copies a stored draft less
    the keys a new read replaces, for the first of them to write over."""

    drafts, statements = {}, {}
    for folder in ("src", "scripts", "workflows"):
        for path in (ROOT / folder).rglob("*.py"):
            tree, name = ast.parse(path.read_text(encoding="utf-8")), path.relative_to(ROOT).as_posix()
            if found := _draft_writes(tree):
                drafts[name] = found
            if found := [
                node.lineno
                for node in ast.walk(tree)
                if isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and EVENT_WRITE.search(node.value)
            ]:
                statements[name] = len(found)
    for path in (ROOT / "supabase/migrations").glob("*.sql"):
        if found := EVENT_WRITE.findall(path.read_text(encoding="utf-8")):
            statements[path.relative_to(ROOT).as_posix()] = len(found)

    assert statements == {"src/argus/domain/ingestion/reconcile/store_postgres.py": 1}
    actions = "src/argus/domain/business/actions/"
    assert sorted(drafts) == [f"{actions}{name}.py" for name in ("mutations", "part_upload", "service")]
    [revised], [settled] = drafts[f"{actions}mutations.py"], drafts[f"{actions}service.py"]
    assert revised.startswith("BusinessResolution(") and revised.endswith(".model_dump(mode='json')")
    assert settled.startswith("resolution.model_copy(") and settled.endswith(".model_dump(mode='json')")
    assert drafts[f"{actions}part_upload.py"] == [
        "{k: v for k, v in business.items() if k not in _READ_LEFT}"
    ]


def _told(steps, strangers):  # noqa: ANN001, ANN202
    store = InMemoryImportStore()
    with store.transaction(OWNER, scope=PERSONAL) as tx:
        for step in strangers:
            receipts.arrive(tx, step)
    with store.transaction(OWNER, scope=SCOPE) as tx:
        return receipts.told(tx, steps)


@pytest.mark.parametrize("seed", receipts.SEEDS)
def test_the_dated_read_names_what_reading_every_receipt_named(faker, monkeypatch, seed):  # noqa: ANN001
    steps, strangers = receipts.seeded(faker, seed, OWNER, CONNECTION, ELSEWHERE)
    dated = _told(steps, strangers)
    monkeypatch.setattr(_MemoryTx, "events_dated", receipts.every)
    before = _told(steps, strangers)

    assert dated == before
    receipts.shows_every_case(steps, before)


def _only_drafts(tx, states, day):  # noqa: ANN001, ANN202
    return [event for event in tx.events(states) if "business" in event.resolution]


def _by_anchor(tx, states, day):  # noqa: ANN001, ANN202
    return [
        event
        for event in tx.events(states)
        if "business" not in event.resolution
        or (event.anchor_on is not None and event.anchor_on.isoformat() == day)
    ]


def _unscoped(tx, states, day):  # noqa: ANN001, ANN202
    return sorted(
        (event for event in tx._s.events.values() if event.state in states),
        key=lambda event: (event.created_at, event.id),
    )


@pytest.mark.parametrize("wrong", [_only_drafts, _by_anchor, _unscoped])
def test_a_wrong_candidate_read_names_other_receipts(faker, monkeypatch, wrong):  # noqa: ANN001
    steps, strangers = receipts.seeded(faker, receipts.SEEDS[0], OWNER, CONNECTION, ELSEWHERE)
    arrivals = steps[: next(at for at, step in enumerate(steps) if step.does != "arrives")]
    monkeypatch.setattr(_MemoryTx, "events_dated", receipts.every)
    before = _told(arrivals, strangers)
    monkeypatch.setattr(_MemoryTx, "events_dated", wrong)

    assert _told(arrivals, strangers) != before
