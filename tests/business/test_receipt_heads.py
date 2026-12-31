"""A receipt its one linked draft closed is read by its head alone. The rule
that says which receipts those are, what a head holds, how the counts read
one, and which tables the heads read needs."""

from __future__ import annotations

import inspect
import re
from dataclasses import fields
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from argus.api.business_drafts import _closed_views, linked_drafts
from argus.domain.business.annotations import UPLOAD_HELD_SQL
from argus.domain.business.bandeja_group import group_of
from argus.domain.business.contracts.deletion import (
    PURGE_AFTER,
    DeletedDocument,
    DeletingActor,
    PreviousDocumentState,
)
from argus.domain.business.list_version import LIST_VERSION_TABLES
from argus.domain.business.receipt_activity import (
    aggregate_activity,
    inbox_counts,
    project_activity,
)
from argus.domain.business.receipts import ReceiptHead, ReceiptHeads
from argus.domain.business.record_origin import UploadIntake
from argus.domain.business.service import BusinessService
from argus.domain.ingestion.reconcile.model import ListedDocument

MADE = datetime(2026, 11, 3, tzinfo=timezone.utc)


def _row(upload: str = "upload", **changed: object) -> dict:
    """The heads read's row of an upload its one linked draft closed."""

    return {
        "upload_id": upload,
        "source": "statement",
        "status": "active",
        "saved": True,
        "completion_cursor": None,
        "supporting": False,
        "receipt_part": False,
        "draft_id": f"draft of {upload}",
        "state": "accepted",
        "created_at": MADE,
        "deleted": None,
        "facts": {"kind": {"value": "expense"}},
        "listed": True,
        "observed": False,
        "named": False,
        **changed,
    }


NO_DRAFT = {
    "draft_id": None,
    "state": None,
    "created_at": None,
    "facts": None,
    "listed": None,
    "observed": None,
    "named": None,
}
#: What makes a rule read more of a receipt than its head holds.
READ_WHOLE = {
    "its draft is open": [_row(state="open")],
    "its draft is being accepted": [_row(state="accepting")],
    "it links no draft": [_row(**NO_DRAFT)],
    "it links two drafts": [_row(), _row(draft_id="another draft")],
    "its read stored no draft": [_row(saved=False)],
    "it has no read": [_row(saved=None)],
    "its upload is disconnected": [_row(status="disconnected")],
    "its upload is not a document": [_row(source="bank")],
    "its draft is joined into another": [_row(listed=False)],
    "a file observed its draft": [_row(observed=True)],
    "an event names its draft a possible duplicate": [_row(named=True)],
}


@pytest.mark.parametrize("state", ["accepted", "dismissed"])
def test_a_receipt_its_one_draft_closed_is_read_by_its_head(state: str) -> None:
    marker = {"at": MADE.isoformat()} if state == "dismissed" else None
    heads = ReceiptHeads.of([_row(state=state, deleted=marker, receipt_part=True)])
    document = ListedDocument("draft of upload", state, MADE, marker, _row()["facts"])
    assert heads.closed == (ReceiptHead("upload", document, True),)
    assert (heads.whole, heads.unread) == ((), ("draft of upload",))


@pytest.mark.parametrize("why", READ_WHOLE)
def test_a_receipt_a_rule_could_read_more_of_is_read_whole(why: str) -> None:
    heads = ReceiptHeads.of(READ_WHOLE[why])
    assert (heads.closed, heads.whole, heads.unread) == ((), ("upload",), ())


def test_a_supporting_file_is_no_receipt_and_a_whole_receipts_draft_stays_read() -> None:
    heads = ReceiptHeads.of(
        [
            _row("closed", completion_cursor="c" * 64),
            _row("open", state="open"),
            _row("open", draft_id="draft of closed"),
            _row("file", supporting=True),
        ]
    )
    assert [head.upload_id for head in heads.closed] == ["closed"]
    assert (heads.whole, heads.supporting) == (("open",), frozenset({"file"}))
    # A whole receipt links the closed one's draft, so its event is still read.
    assert heads.unread == ()
    assert heads.seen == {"closed": "c" * 64, "open": None, "file": None}


def test_a_head_has_no_field_for_what_was_not_read() -> None:
    assert [field.name for field in fields(ListedDocument)] == [
        "id",
        "state",
        "created_at",
        "deleted",
        "facts",
    ]
    assert [field.name for field in fields(ReceiptHead)] == [
        "upload_id",
        "draft",
        "receipt_part",
        "saved_at",
    ]
    heads = ReceiptHeads.of([_row(draft_id=str(uuid4()))]).closed
    assert heads[0].saved_at is None
    intake = UploadIntake(frozenset(), {})
    [view] = _closed_views(heads, intake)
    assert view.keys() == {"id", "email_original", "status", "deleted", "activity", "bandeja_group"}
    # A reader that needs a whole receipt fails on a head. It never reads an empty value.
    with pytest.raises(KeyError):
        view["received_at"]
    with pytest.raises(AttributeError):
        heads[0].draft.resolution  # noqa: B018
    with pytest.raises(AssertionError):
        _closed_views(heads, intake, {})


def test_an_arrival_read_carries_the_saved_upload_time() -> None:
    heads = ReceiptHeads.of([_row(draft_id=str(uuid4()), saved_at=MADE)]).closed
    intake = UploadIntake(frozenset(), {})
    [plain] = _closed_views(heads, intake)
    assert "received_at" not in plain
    [view] = _closed_views(heads, intake, {})
    assert view["received_at"] == MADE


@pytest.mark.parametrize("state", ["accepted", "dismissed"])
def test_no_count_reads_a_closed_receipts_question_about_a_repeat(state: str) -> None:
    [head] = _closed_views(
        ReceiptHeads.of([_row(state=state)]).closed, UploadIntake(frozenset(), {})
    )
    # Read whole, its draft still asks whether it repeats another purchase.
    asking = {
        **head,
        "attention": "duplicate",
        "duplicate_receipt_id": "another upload",
        "received_at": MADE,
    }
    activity = project_activity(asking, completion="c" * 64, seen=None).wire()
    assert (activity, group_of(asking, None)) == (head["activity"], head["bandeja_group"])


def _deleted(ago: timedelta) -> dict:
    return DeletedDocument(
        at=datetime.now(timezone.utc) - ago,
        actor=DeletingActor(actor_id=uuid4()),
        key=str(uuid4()),
        previous_state=PreviousDocumentState(state="open", group=None),
    ).stored()


def test_the_counts_read_a_head_as_they_read_its_receipt() -> None:
    emailed = (("delivery",), True, None)
    heads = ReceiptHeads.of(
        [
            _row("accepted"),
            _row("deleted", state="dismissed", deleted=_deleted(timedelta(days=1))),
            _row("legacy", state="dismissed"),
            _row(
                "purged",
                state="dismissed",
                deleted=_deleted(PURGE_AFTER + timedelta(days=1)),
            ),
            _row("second part", receipt_part=True),
            _row("the email itself"),
        ]
    )
    views = _closed_views(
        heads.closed, UploadIntake(frozenset(), {"the email itself": emailed})
    )
    assert [view["id"] for view in views] == ["accepted", "deleted", "legacy", "the email itself"]
    found = inbox_counts(views)
    assert {name: count for name, count in found.items() if count} == {
        "confirmed_count": 1,
        "dismissed_count": 2,
        "bandeja_eliminados_count": 1,
    }
    assert aggregate_activity(views) == {
        "reading_count": 0,
        "unread_count": 0,
        "presentation": "none",
    }


@pytest.mark.parametrize(
    ("arrivals", "dates"),
    [(False, False), (True, False), (True, True)],
    ids=["plain", "arrivals", "dates"],
)
def test_the_heads_read_no_table_the_whole_read_does_not(arrivals: bool, dates: bool) -> None:
    sent: list[str] = []
    scope = SimpleNamespace(
        person_id=str(uuid4()),
        acting_person_id=str(uuid4()),
        owner=SimpleNamespace(space_id=str(uuid4())),
    )
    tx = SimpleNamespace(rows=lambda statement, params: sent.append(statement) or [])
    BusinessService._heads(None, tx, scope, arrivals=arrivals, dates=dates)
    assert sent
    tables = {
        table
        for statement in sent
        for table in re.findall(r"\b(?:from|join)\s+\(?(public\.\w+)", statement)
    }
    assert "public.financial_import_events" in tables
    # A link or an observation is not in the list version. The whole read's
    # own statements read them, so the heads read no table it does not.
    whole_read = inspect.getsource(linked_drafts) + UPLOAD_HELD_SQL
    unversioned = tables - set(LIST_VERSION_TABLES)
    assert unversioned == {table for table in unversioned if table in whole_read}
