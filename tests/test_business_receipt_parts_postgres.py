"""Joined receipts use the original reads, over the real routes and grant."""

from decimal import Decimal
from uuid import uuid4

import pytest

from tests import test_business_listos_postgres as inbox

people = inbox.people
rig = inbox.rig
pytestmark = inbox.pytestmark


def _join(world, ids, *, key=None, headers=None):
    return world.client.post(
        f"{inbox.API}/business/drafts/join",
        json={"draft_ids": ids},
        headers={
            **(headers or world.alice.headers),
            "Idempotency-Key": key or str(uuid4()),
        },
    )


def test_two_read_attention_receipts_join_in_arrival_order_without_another_read(rig):
    first = inbox._read(rig, {"rnc": None})
    second = inbox._read(rig, {"ncf": None})
    assert inbox._label(rig, first) == inbox._label(rig, second) == "needs_attention"
    first_draft, second_draft = (
        inbox._named_draft(rig, receipt) for receipt in (first, second)
    )
    old_calls = list(rig.stub.calls)
    key = str(uuid4())
    response = _join(rig, [second_draft, first_draft], key=key)
    assert response.status_code == 200, response.text
    assert _join(rig, [second_draft, first_draft], key=key).status_code == 200
    dossier = inbox._get(rig, f"/business/drafts/{first_draft}/dossier")
    assert [part["receipt_id"] for part in dossier["parts"]] == [first, second]
    first_part, second_part = dossier["parts"]
    assert {"channel", "sent_by", "filename", "size_bytes"} == set(first_part["display_fields"])
    assert "channel" not in second_part["display_fields"]
    assert "sent_by" not in second_part["display_fields"]
    assert ("filename" in second_part["display_fields"]) == (first_part["filename"] != second_part["filename"])
    assert ("size_bytes" in second_part["display_fields"]) == (first_part["size_bytes"] != second_part["size_bytes"])
    page = inbox._get(rig, "/business/receipts", view="all")
    assert [(row["id"], row["part_count"]) for row in page["items"]] == [(first, 2)]
    assert [part["display_fields"] for part in page["items"][0]["part_origins"]] == [
        ["channel", "sent_by"], [],
    ]
    assert rig.stub.calls == old_calls



def test_search_by_secondary_name_returns_only_joined_draft_then_original_after_separate(rig):
    first = inbox._read(rig, {"rnc": None})
    kept = inbox._named_draft(rig, first)
    inbox._set_read(rig, 21, {"ncf": None})
    uploaded = rig.client.post(
        f"{inbox.API}/business/receipts",
        content=inbox.RECEIPT + b"secondary-name",
        headers={
            **rig.alice.headers,
            "Content-Type": "image/png",
            "Idempotency-Key": str(uuid4()),
            "X-Document-Filename": "imagen-lateral.png",
        },
    )
    assert uploaded.status_code == 200, uploaded.text
    second = uploaded.json()["id"]
    other = inbox._named_draft(rig, second)
    assert _join(rig, [kept, other]).status_code == 200

    def found():
        groups = inbox._get(rig, "/business/search", q="imagen-lateral.png")["groups"]
        return [
            (row["receipt_id"], row["draft_id"])
            for group in groups if group["kind"] == "documents"
            for row in group["rows"]
        ]

    assert found() == [(first, kept)]
    assert _separate(rig, kept).status_code == 200
    assert found() == [(second, other)]

def _separate(world, draft_id):
    return world.client.post(
        f"{inbox.API}/business/drafts/{draft_id}/separate",
        headers={**world.alice.headers, "Idempotency-Key": str(uuid4())},
    )


def _dossier(world, draft_id):
    return inbox._get(world, f"/business/drafts/{draft_id}/dossier")


def _indexed(world):
    with inbox.Connection.connect(inbox.shared.DSN) as db:
        return {
            str(row[0])
            for row in db.execute(
                "select receipt_id from public.business_search_index "
                "where kind='documents' and space_id=%s",
                (world.alice.space_id,),
            )
        }


def _pair(world):
    def half(byte, missing):
        inbox._set_read(world, 21, {missing: None})
        return inbox._upload(world, inbox.RECEIPT + bytes([byte])).json()["id"]

    first = half(1, "rnc")
    second = half(2, "ncf")
    return (first, second), tuple(
        inbox._named_draft(world, row) for row in (first, second)
    )


def test_separating_restores_each_original_read_index_and_history_without_rereading(rig):
    receipts, drafts = _pair(rig)
    first, second = receipts
    kept, other = drafts
    originals = [_dossier(rig, key) for key in drafts]
    assert _indexed(rig) == set(receipts)
    assert inbox._counts(rig) == (0, 2)
    response = _join(rig, list(drafts))
    assert response.status_code == 200, response.text
    assert _indexed(rig) == {first}
    assert inbox._counts(rig) == (1, 0)
    assert inbox._label(rig, first) == "ready"
    inbox._review(
        rig,
        inbox._named(rig, first),
        {
            "facts": inbox._known({"counterparty": "Nombre humano sintético"}),
        },
    )
    response = _separate(rig, kept)
    assert response.status_code == 200, response.text
    assert _indexed(rig) == {first, second}
    assert inbox._counts(rig) == (0, 2)
    for key, receipt, original in zip((kept, other), receipts, originals, strict=False):
        got = _dossier(rig, key)
        assert got["facts"] == original["facts"]
        assert [item["receipt_id"] for item in got["parts"]] == [receipt]
        changes = [item["part_change"] for item in got["history"] if item["part_change"]]
        assert [item["action"] for item in changes] == ["joined", "separated"]
        assert changes[-1]["hand_edits_lost"]
    assert len(rig.stub.calls) == 2


def _command(world, draft_id, action):
    response = world.client.post(
        f"{inbox.API}/business/drafts/{draft_id}/{action}",
        json={},
        headers={**world.alice.headers, "Idempotency-Key": str(uuid4())},
    )
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("accepted", [False, True])
def test_delete_splits_restores_one_unaccepted_and_purges_the_other(rig, accepted):
    receipts, drafts = _pair(rig)
    kept, retired = drafts
    originals = [_dossier(rig, key)["facts"] for key in drafts]
    assert _join(rig, list(drafts)).status_code == 200
    if accepted:
        response = inbox._approve_alone(rig, inbox._named(rig, receipts[0]))
        assert response.status_code == 200, response.text
    _command(rig, kept, "delete")
    removed = [
        r
        for r in inbox._get(rig, "/business/receipts", view="all")["items"]
        if r["bandeja_group"]["group"] == "eliminados"
    ]
    assert {item["id"] for item in removed} == set(receipts)
    assert all(item["part_count"] == 1 for item in removed)
    # Removed documents are still separate documents until their individual purge.
    assert _indexed(rig) == set(receipts)
    _command(rig, kept, "restore")
    restored = _dossier(rig, kept)
    assert restored["review_state"] == "open"
    assert restored["facts"] == originals[0]
    assert not next(
        entry["part_change"]["hand_edits_lost"]
        for entry in restored["history"]
        if (entry["part_change"] or {}).get("action") == "separated"
    )
    assert _indexed(rig) == set(receipts)
    assert _dossier(rig, retired)["deleted"] is not None
    _command(rig, retired, "purge")
    assert _indexed(rig) == {receipts[0]}
    assert [
        r["id"] for r in inbox._get(rig, "/business/receipts", view="all")["items"]
    ] == [receipts[0]]


def test_conflicting_totals_have_one_reason_without_disabling_approval_checks(rig):
    drafts = [
        inbox._named_draft(rig, inbox._read(rig, {"rnc": None, "occurred_on": "2001-02-03"}))
        for _ in range(2)
    ]
    assert _join(rig, drafts).status_code == 200
    got = _dossier(rig, drafts[0])
    assert [flag["code"] for flag in got["review_flags"] if flag["field"] == "amount"] == ["parts_mismatch"]
    assert "missing_amount" not in got["listo_gaps"]
    assert "missing_rnc" in got["listo_gaps"]  # A different, actually missing field stays.
    assert got["reasons"]["blocked"]["field"] == "occurred_on"  # Bad date, not the missing total.
    assert not got["approval_available"]
    assert inbox._approve_alone(rig, got).status_code == 422


def test_direction_conflict_stays_missing_cannot_be_accepted_or_exported(rig):
    from tests.tax_id_support import business_rnc
    from tests.test_business_sin_comprobante_postgres import _packet

    own = business_rnc()
    with inbox.Connection.connect(inbox.shared.DSN) as db:
        db.execute(
            "update public.spaces set business_rnc=%s where id=%s",
            (own, rig.alice.space_id),
        )
    first = inbox._read(rig, {"rnc": inbox.SUPPLIER, "ncf": None})
    second = inbox._read(rig, {"rnc": own, "ncf": None})
    drafts = [inbox._named_draft(rig, receipt) for receipt in (first, second)]
    assert [_dossier(rig, key)["document_type"] for key in drafts] == ["recibo", "venta"]
    joined = _join(rig, drafts)
    assert joined.status_code == 200, joined.text
    got = _dossier(rig, drafts[0])
    assert got["document_type"] is None
    assert got["facts"]["kind"]["value"] is None
    assert ("parts_mismatch", "document_type") in {
        (f["code"], f["field"]) for f in got["review_flags"]
    }
    assert not got["approval_available"]
    assert inbox._label(rig, first) == "needs_attention"
    assert inbox._results(inbox._approve_many(rig, [inbox._named(rig, first)])) == [
        ("refused", "business_parts_direction_required")
    ]
    assert inbox._approve_alone(rig, inbox._named(rig, first)).status_code == 422
    packet = _packet(rig, "2026-01-01", "2026-12-31")
    assert [packet["forms"][form]["record_count"] for form in ("606", "607")] == [0, 0]
    report = rig.client.post(
        f"{inbox.API}/business/reports/query", json={}, headers=rig.alice.headers
    )
    assert report.status_code == 200, report.text
    assert report.json()["items"] == []
    inbox._review(rig, inbox._named(rig, first), {"document_type": "recibo"})
    corrected = _dossier(rig, drafts[0])
    assert corrected["document_type"] == "recibo"
    assert "document_type" not in {f["field"] for f in corrected["review_flags"]}


def _add(world, draft, content, *, key=None, headers=None):
    return world.client.post(
        f"{inbox.API}/business/drafts/{draft}/parts",
        files={"file": ("segunda.png", content, "image/png")},
        headers={
            **(headers or world.alice.headers),
            "Idempotency-Key": key or str(uuid4()),
        },
    )


def test_add_uploads_one_new_part_reads_it_once_and_fills_the_kept_draft(rig):
    first = inbox._read(rig, {"rnc": None})
    draft = inbox._named_draft(rig, first)
    inbox._set_read(rig, 1, {"ncf": None})
    content = inbox.RECEIPT + b"parte dos"
    key = str(uuid4())
    added = _add(rig, draft, content, key=key)
    assert added.status_code == 200, added.text
    assert _add(rig, draft, content, key=key).status_code == 200
    got = _dossier(rig, draft)
    assert [part["read_state"] for part in got["parts"]] == ["read", "read"]
    assert got["facts"]["fiscal"]["rnc"]["value"] == inbox.SUPPLIER
    assert inbox._label(rig, first) == "ready"
    assert len(rig.stub.calls) == 2
    assert _indexed(rig) == {first}
    assert [
        rev["part_change"]["action"] for rev in got["history"] if rev["part_change"]
    ] == ["added", "filled"]


@pytest.mark.parametrize("change", ["edit", "separate", "delete"])
def test_a_late_part_read_writes_only_to_its_same_open_owner(rig, monkeypatch, change):
    import asyncio

    from tests import document_reads_support as reads

    first = inbox._read(rig, {"rnc": None})
    kept = inbox._named_draft(rig, first)
    inbox._set_read(rig, 1, {"ncf": None})
    waiting = []

    async def remember(*args):
        waiting.append(args)

    with monkeypatch.context() as paused:
        paused.setattr(reads, "read_receipt", remember)
        added = _add(rig, kept, inbox.RECEIPT + b"lectura pendiente")
    assert added.status_code == 200, added.text
    receipt = added.json()["receipt_id"]
    assert len(waiting) == 1
    if change == "edit":
        inbox._review(
            rig,
            inbox._named(rig, first),
            {
                "facts": inbox._known({"counterparty": "Campo escrito a mano"}),
            },
        )
    elif change == "separate":
        response = _separate(rig, kept)
        assert response.status_code == 200, response.text
    else:
        _command(rig, kept, "delete")
    before = _dossier(rig, kept)
    asyncio.run(reads.read_receipt(*waiting[0]))
    after = _dossier(rig, kept)
    with inbox.Connection.connect(inbox.shared.DSN) as db:
        assert db.execute(
            "select batch is not null from public.financial_document_extractions "
            "where connection_id=%s",
            (receipt,),
        ).fetchone() == (True,)
    if change == "edit":
        assert after["facts"]["counterparty"]["value"] == "Campo escrito a mano"
        assert after["facts"]["fiscal"]["rnc"]["value"] == inbox.SUPPLIER
    else:
        assert (after["version"], after["facts"]) == (before["version"], before["facts"])
    assert len(rig.stub.calls) == 2


def test_failed_part_read_keeps_facts_and_existing_retry_fills_the_same_draft(rig):
    first = inbox._read(rig, {"rnc": None})
    kept = inbox._named_draft(rig, first)
    original = _dossier(rig, kept)
    rig.stub.failure = "document_extraction_failed"
    answer = _add(rig, kept, inbox.RECEIPT + b"leer de nuevo")
    assert answer.status_code == 200, answer.text
    receipt = answer.json()["receipt_id"]
    failed = _dossier(rig, kept)
    assert failed["facts"] == original["facts"]
    assert failed["parts"][1]["read_state"] == "cant_read"
    inbox._set_read(rig, 1, {"ncf": None})
    with inbox.Connection.connect(inbox.shared.DSN) as db:
        db.execute(
            "update public.business_client_grants set business_role='editor' where id=%s",
            (rig.grant_a,),
        )
    member = inbox.scope._as(rig.bob, rig.grant_a)
    ordinary = rig.client.post(
        f"{inbox.API}/business/receipts/{first}/prepare",
        headers={**member, "X-Extraction-Consent": "true"},
    )
    assert ordinary.status_code == 422 and "business_action_required" in ordinary.text
    prepared = rig.client.post(
        f"{inbox.API}/business/receipts/{receipt}/prepare",
        headers={
            **member,
            "X-Extraction-Consent": "true",
            "Idempotency-Key": str(uuid4()),
        },
    )
    assert prepared.status_code == 200, prepared.text
    assert _dossier(rig, kept)["facts"]["fiscal"]["rnc"]["value"] == inbox.SUPPLIER
    assert _indexed(rig) == {first}


def test_a_late_completion_does_not_write_to_an_accepted_record(rig):
    """Replay the policy evaluation for a captured file after a real acceptance.
    The individual prepare ledger can also suppress replay before this point."""
    from argus.domain.business.actions.part_upload import finish
    from argus.domain.business.contracts.actions import AttachmentPreparationBinding
    from argus.domain.business.contracts.authority import TrustedActor
    from argus.domain.business.transactions import transaction

    first = inbox._read(rig, {"rnc": None})
    kept = inbox._named_draft(rig, first)
    inbox._set_read(rig, 1, {"ncf": None})
    added = _add(rig, kept, inbox.RECEIPT + b"otro original")
    assert added.status_code == 200, added.text
    receipt_id = added.json()["receipt_id"]
    approved = inbox._approve_alone(rig, inbox._named(rig, first))
    assert approved.status_code == 200, approved.text
    before = _dossier(rig, kept)
    with inbox.Connection.connect(inbox.shared.DSN) as db:
        batch, raw = db.execute(
            "select batch,preparation_binding from public.financial_document_extractions"
            " where connection_id=%s",
            (receipt_id,),
        ).fetchone()
    assert batch is not None
    binding = AttachmentPreparationBinding.model_validate(raw)
    assert binding.receipt_part
    service = rig.documents.business_actions
    context = service.resolve_actor(
        TrustedActor(
            actor_id=binding.actor.actor_id,
            actor_kind="extractor",
            space_id=binding.space_id,
        ),
        grant_id=binding.actor.grant_id,
    )
    with transaction(service.authority, context, "prepare") as tx:
        assert finish(tx, binding).draft_id is None
    after = _dossier(rig, kept)
    assert (after["version"], after["facts"]) == (before["version"], before["facts"])
    assert after["review_state"] == "accepted"


def test_a_budget_held_added_file_stays_attached_and_resumes_once_next_day(
    rig, monkeypatch
):
    import asyncio

    from argus.domain.business.read_budget import PostgresReadBudget, ReadBudgetSettings

    from tests.document_reads_support import read_receipt
    from tests.test_business_read_resume_postgres import Clock
    from workflows.read_resume import ReadResume

    clock = Clock()
    documents = rig.documents
    budget = PostgresReadBudget(
        documents.business_actions.authority.pool, ReadBudgetSettings(per_day=1)
    )
    monkeypatch.setattr(documents.hub, "clock", clock)
    monkeypatch.setattr(documents, "read_budget", budget)
    first = inbox._read(rig, {"rnc": None})
    kept = inbox._named_draft(rig, first)
    from datetime import timedelta

    clock.now += timedelta(seconds=1)
    before = _dossier(rig, kept)
    inbox._set_read(rig, 1, {"ncf": None})
    response = _add(rig, kept, inbox.RECEIPT + b"parte en espera")
    assert response.status_code == 200, response.text
    receipt = response.json()["receipt_id"]
    pending = _dossier(rig, kept)
    assert pending["facts"] == before["facts"]
    assert [(p["receipt_id"], p["read_state"]) for p in pending["parts"]] == [
        (first, "read"),
        (receipt, "held"),
    ]
    assert len(rig.stub.calls) == 1
    every = documents.store.refused_before
    monkeypatch.setattr(
        documents.store,
        "refused_before",
        lambda **q: [r for r in every(**q) if r[0] == rig.alice.id],
    )
    clock.now = clock.after_midnight
    assert ReadResume(documents).run(clock())["requeued"] == 1
    asyncio.run(read_receipt(documents, rig.alice.id, receipt))
    assert _dossier(rig, kept)["parts"][1]["read_state"] == "read"
    assert len(rig.stub.calls) == 2


def test_join_refusals_are_explicit_and_two_part_records_take_no_more_files(rig):
    receipts, drafts = _pair(rig)
    first, second = drafts
    third = inbox._named_draft(rig, inbox._read(rig))
    checks = [
        ([first], "two_distinct_required"),
        ([first, first], "two_distinct_required"),
        ([first, second, third], "two_distinct_required"),
        ([first, third], "read_attention_required"),
    ]
    for chosen, reason in checks:
        answer = _join(rig, chosen)
        assert answer.status_code == 422, answer.text
        assert reason in answer.text
    assert _join(rig, list(drafts)).status_code == 200
    answer = _join(rig, [first, third])
    assert answer.status_code == 422 and "one_file_required" in answer.text
    answer = _add(rig, first, inbox.RECEIPT + b"tercera")
    assert answer.status_code == 422 and "one_file_required" in answer.text
    assert inbox._approve_alone(rig, inbox._named(rig, receipts[0])).status_code == 200
    for answer in (
        _join(rig, [first, third]),
        _separate(rig, first),
        _add(rig, first, inbox.RECEIPT + b"rechazado"),
    ):
        assert answer.status_code == 422 and "record_not_open" in answer.text
    _command(rig, first, "delete")
    assert "record_not_open" in _join(rig, [first, third]).text
    assert len(rig.stub.calls) == 3


@pytest.mark.parametrize("role", ["admin", "editor", "viewer"])
def test_only_members_with_prepare_can_change_parts_and_every_member_can_read(rig, role):
    receipts, drafts = _pair(rig)
    kept, other = drafts
    with inbox.Connection.connect(inbox.shared.DSN) as db:
        db.execute(
            "update public.business_client_grants set business_role=%s where id=%s",
            (role, rig.grant_a),
        )
    member = inbox.scope._as(rig.bob, rig.grant_a)
    unrelated = _join(rig, list(drafts), headers=rig.bob.headers)
    assert unrelated.status_code == 404, unrelated.text
    answer = _join(rig, list(drafts), headers=member)
    if role == "viewer":
        assert answer.status_code == 403, answer.text
        assert (
            _add(rig, kept, inbox.RECEIPT + b"solo lectura", headers=member).status_code
            == 403
        )
        answer = _join(rig, list(drafts))
    assert answer.status_code == 200, answer.text
    visible = inbox._get(rig, f"/business/drafts/{kept}/dossier", member)
    assert [item["receipt_id"] for item in visible["parts"]] == list(receipts)
    separate = rig.client.post(
        f"{inbox.API}/business/drafts/{kept}/separate",
        headers={**member, "Idempotency-Key": str(uuid4())},
    )
    assert separate.status_code == (403 if role == "viewer" else 200), separate.text


def test_purging_the_formerly_accepted_part_removes_its_reversed_money_only(rig):
    receipts, drafts = _pair(rig)
    assert _join(rig, list(drafts)).status_code == 200
    assert inbox._approve_alone(rig, inbox._named(rig, receipts[0])).status_code == 200
    with inbox.Connection.connect(inbox.shared.DSN) as db:
        (activity,) = db.execute(
            "select activity_id from public.financial_import_events where id=%s",
            (drafts[0],),
        ).fetchone()
    _command(rig, drafts[0], "delete")
    _command(rig, drafts[1], "purge")
    with inbox.Connection.connect(inbox.shared.DSN) as db:
        assert db.execute(
            "select reversed_at is not null from public.financial_activity_groups where id=%s",
            (activity,),
        ).fetchone() == (True,)
    _command(rig, drafts[0], "purge")
    with inbox.Connection.connect(inbox.shared.DSN) as db:
        assert (
            db.execute(
                "select 1 from public.financial_activity_groups where id=%s", (activity,)
            ).fetchone()
            is None
        )


@pytest.mark.parametrize(
    "status,error", [("preparing", None), ("needs_attention", "unreadable_document")]
)
def test_join_refuses_a_draft_whose_only_file_is_reading_or_could_not_be_read(
    rig, status, error
):
    receipts, drafts = _pair(rig)
    with inbox.Connection.connect(inbox.shared.DSN) as db:
        db.execute(
            "update public.financial_document_extractions set draft=draft || %s where connection_id=%s",
            (inbox.Jsonb({"status": status, "error_code": error}), receipts[0]),
        )
    answer = _join(rig, list(drafts))
    assert answer.status_code == 422, answer.text
    assert "business_parts_read_attention_required" in answer.text
    assert _indexed(rig) == set(receipts)


def test_part_commands_each_appear_once_in_activity_and_each_accepted_record_once_in_registros(
    rig,
):
    receipts, drafts = _pair(rig)
    key = str(uuid4())
    for _ in range(2):
        assert _join(rig, list(drafts), key=key).status_code == 200
    assert _separate(rig, drafts[0]).status_code == 200
    inbox._set_read(rig, 21, {"ncf": None})
    content = inbox.RECEIPT + b"otra foto"
    key = str(uuid4())
    for _ in range(2):
        assert _add(rig, drafts[0], content, key=key).status_code == 200
    events = inbox._get(rig, "/business/activity")["items"]
    assert [
        e["action"]
        for e in events
        if e["action"] in {"add_part", "join_parts", "separate_parts"}
    ] == ["add_part", "separate_parts", "join_parts"]
    assert inbox._approve_alone(rig, inbox._named(rig, receipts[0])).status_code == 200
    result = rig.client.post(
        f"{inbox.API}/business/reports/query", json={}, headers=rig.alice.headers
    )
    assert result.status_code == 200, result.text
    assert len(result.json()["items"]) == 1



def test_joined_history_returns_part_revisions_by_event_time_and_version(rig):
    _, drafts = _pair(rig)
    kept = drafts[0]
    assert _join(rig, list(drafts)).status_code == 200
    assert _separate(rig, kept).status_code == 200
    inbox._set_read(rig, 24, {"ncf": None})
    assert _add(rig, kept, inbox.RECEIPT + b"history order").status_code == 200
    parts = {
        row["part_change"]["action"]: row["version"]
        for row in _dossier(rig, kept)["history"] if row["part_change"]
    }
    joined, separated, added = (parts[action] for action in ("joined", "separated", "added"))
    before = "2026-12-09T16:00:00.614301+00:00"
    newer = "2026-12-09T16:00:00.614665+00:00"
    with inbox.Connection.connect(inbox.shared.DSN) as db:
        # Backdate only the test revisions; the live history is immutable.
        db.execute("set local session_replication_role=replica")
        for version, timestamp in [(joined, newer), (separated, before), (added, newer)]:
            db.execute(
                "update public.business_draft_revisions set created_at=%s::timestamptz"
                " where draft_id=%s and version=%s",
                (timestamp, kept, version),
            )
    projected = [
        row["version"] for row in _dossier(rig, kept)["history"]
        if row["version"] in (joined, separated, added)
    ]
    assert projected == [separated, joined, added]


def test_deleting_accepted_joined_document_updates_registros_rows_and_totals(rig):
    receipts, drafts = _pair(rig)
    assert _join(rig, list(drafts)).status_code == 200
    assert inbox._approve_alone(rig, inbox._named(rig, receipts[0])).status_code == 200
    other = inbox._read(rig)
    other_draft = inbox._named_draft(rig, other)
    assert inbox._approve_alone(rig, inbox._named(rig, other)).status_code == 200

    def report():
        response = rig.client.post(
            f"{inbox.API}/business/reports/query",
            json={"schema_version": 2, "filters": {"record_families": ["purchase"], "currencies": ["DOP"]}},
            headers=rig.alice.headers,
        )
        assert response.status_code == 200, response.text
        view = response.json()
        total = next(line for line in view["totals"] if line["basis"] == "document_net_family_amount" and line["kind"] == "expense")
        itbis = next(line for line in view["fiscal_totals"] if line["basis"] == "itbis")
        numbers = (view["matching_count"], Decimal(total["amount"]), Decimal(itbis["amount"]))
        return {row["draft_id"]: row for row in view["items"]}, numbers

    before, counts = report()
    assert set(before) == {drafts[0], other_draft}
    deleted = before[drafts[0]]
    survivor = before[other_draft]
    removed_net, removed_itbis = Decimal(deleted["net_amount"]), Decimal(deleted["itbis_amount"])
    surviving_net, surviving_itbis = Decimal(survivor["net_amount"]), Decimal(survivor["itbis_amount"])
    assert counts == (2, removed_net + surviving_net, removed_itbis + surviving_itbis)
    _command(rig, drafts[0], "delete")
    remaining, totals = report()
    assert set(remaining) == {other_draft}
    assert totals == (1, surviving_net, surviving_itbis)

def test_in_flight_acceptance_refuses_all_three_commands_without_a_read(rig):
    receipts, drafts = _pair(rig)
    with inbox.Connection.connect(inbox.shared.DSN) as db:
        db.execute(
            "update public.financial_import_events set state='accepting', accept_key=%s where id=%s",
            (str(uuid4()), drafts[0]),
        )
    before = len(rig.stub.calls)
    for response in (
        _join(rig, list(drafts)),
        _separate(rig, drafts[0]),
        _add(rig, drafts[0], inbox.RECEIPT + b"parte"),
    ):
        assert (
            response.status_code == 422
            and "business_parts_record_not_open" in response.text
        )
    assert _indexed(rig) == set(receipts)
    assert len(rig.stub.calls) == before


def test_part_columns_and_private_index_projection_do_not_grant_client_access(rig):
    with inbox.Connection.connect(inbox.shared.DSN) as db:
        for table, field in (
            ("business_draft_sources", "receipt_part"),
            ("business_draft_revisions", "part_change"),
        ):
            assert db.execute(
                "select relrowsecurity from pg_class where oid=%s::regclass",
                ("public." + table,),
            ).fetchone() == (True,)
            for role in ("anon", "authenticated"):
                for operation in ("SELECT", "INSERT", "UPDATE"):
                    assert not db.execute(
                        "select has_column_privilege(%s,%s,%s,%s)",
                        (role, "public." + table, field, operation),
                    ).fetchone()[0]
        for role in ("anon", "authenticated"):
            assert not db.execute(
                "select has_table_privilege(%s,'argus_private.business_search_projection','SELECT')",
                (role,),
            ).fetchone()[0]


def test_an_existing_receipt_cannot_be_attached_as_another_records_new_upload(rig):
    receipts, drafts = _pair(rig)
    calls = tuple(rig.stub.calls)
    result = _add(rig, drafts[0], inbox.RECEIPT + bytes([2]))
    assert (
        result.status_code == 422 and "business_parts_file_already_linked" in result.text
    )
    assert _indexed(rig) == set(receipts)
    assert [_dossier(rig, draft)["parts"][0]["receipt_id"] for draft in drafts] == list(
        receipts
    )
    assert tuple(rig.stub.calls) == calls


def test_export_of_open_drafts_keeps_both_files_but_only_the_joined_record(rig):
    import json

    from tests.test_business_export_postgres import unpack

    receipts, drafts = _pair(rig)
    assert _join(rig, list(drafts)).status_code == 200
    response = rig.client.get(
        f"{inbox.API}/business/exports",
        params={"start": "2026-01-01", "end": "2026-12-31"},
        headers=rig.alice.headers,
    )
    assert response.status_code == 200, (
        response.text[:400] if not response.is_success else ""
    )
    manifest = json.loads(unpack(response.content)["manifest.json"])
    assert [row["draft_id"] for row in manifest["unresolved_drafts"]] == [drafts[0]]
    assert len(manifest["sources"]) == len(receipts)


@pytest.mark.parametrize("turned_off", ["before_add", "while_saving", "before_provider"])
def test_added_part_is_saved_unread_until_reading_is_enabled(
    rig, monkeypatch, turned_off
):
    from tests.test_business_reading_setting_postgres import SCOPE_VERSION

    first = inbox._read(rig, {"rnc": None})
    kept = inbox._named_draft(rig, first)
    original = _dossier(rig, kept)
    inbox._set_read(rig, 1, {"ncf": None})
    if turned_off == "before_add":
        assert inbox._reading(rig, False).status_code == 200

    store = rig.documents.store
    capture, source = store.capture, store.source
    revoked = []

    def revoke(connection_id):
        rig.documents.business_receipt_consent.set(
            rig.alice.space_id, rig.alice.id, enabled=False, version=SCOPE_VERSION
        )
        revoked.append(connection_id)

    def turn_off_before_custody(**kwargs):
        # The upload chose its consent before entering the write.
        assert kwargs["draft"].consent
        revoke(kwargs["draft"].connection_id)
        return capture(**kwargs)

    def turn_off_before_reader(**kwargs):
        if not revoked:
            revoke(kwargs["connection_id"])
        return source(**kwargs)

    with monkeypatch.context() as during_add:
        if turned_off == "while_saving":
            during_add.setattr(store, "capture", turn_off_before_custody)
        elif turned_off == "before_provider":
            during_add.setattr(store, "source", turn_off_before_reader)
        answer = _add(rig, kept, inbox.RECEIPT + b"parte sin leer")
    assert answer.status_code == 200, answer.text
    second = answer.json()["receipt_id"]
    assert revoked == ([] if turned_off == "before_add" else [second])
    unread = _dossier(rig, kept)
    assert [(part["receipt_id"], part["read_state"]) for part in unread["parts"]] == [
        (first, "read"),
        (second, "not_read"),
    ]
    assert unread["facts"] == original["facts"]
    assert rig.stub.calls == [first]

    inbox._review(
        rig,
        inbox._named(rig, first),
        {"facts": inbox._known({"counterparty": "Nombre escrito a mano"})},
    )
    response = inbox._reading(rig, True)
    assert response.status_code == 200, response.text
    after = _dossier(rig, kept)
    assert after["parts"][1]["read_state"] == "read"
    assert after["facts"]["counterparty"]["value"] == "Nombre escrito a mano"
    assert after["facts"]["fiscal"]["ncf"] == original["facts"]["fiscal"]["ncf"]
    assert after["facts"]["fiscal"]["rnc"]["value"] == inbox.SUPPLIER
    assert inbox._reading(rig, True).status_code == 200
    assert rig.stub.calls == [first, second]


@pytest.mark.parametrize("change", ["accepted", "deleted", "separated"])
def test_enabling_reading_cannot_change_the_former_open_record(rig, change):
    first = inbox._read(rig)
    kept = inbox._named_draft(rig, first)
    assert inbox._reading(rig, False).status_code == 200
    inbox._set_read(rig, 2, {"rnc": inbox.OTHER_SUPPLIER})
    attached = _add(rig, kept, inbox.RECEIPT + b"parte a destiempo")
    assert attached.status_code == 200, attached.text
    second = attached.json()["receipt_id"]
    assert [p["read_state"] for p in _dossier(rig, kept)["parts"]] == [
        "read",
        "not_read",
    ]

    if change == "accepted":
        response = inbox._approve_alone(rig, inbox._named(rig, first))
        assert response.status_code == 200, response.text
    elif change == "deleted":
        _command(rig, kept, "delete")
    else:
        response = _separate(rig, kept)
        assert response.status_code == 200, response.text
    before = _dossier(rig, kept)
    response = inbox._reading(rig, True)
    assert response.status_code == 200, response.text
    after = _dossier(rig, kept)
    assert (after["version"], after["facts"], after["review_state"]) == (
        before["version"],
        before["facts"],
        before["review_state"],
    )
    assert rig.stub.calls == [first, second]
    with inbox.Connection.connect(inbox.shared.DSN) as db:
        assert db.execute(
            "select batch is not null from public.financial_document_extractions "
            "where connection_id=%s",
            (second,),
        ).fetchone() == (True,)
