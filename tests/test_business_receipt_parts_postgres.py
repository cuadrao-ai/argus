"""Two files joined as one receipt are read once, together, and that reading
is the record's. Over the real routes, grant and Postgres."""

import asyncio
from io import BytesIO
from uuid import uuid4

import pytest
from PIL import Image

from tests import test_business_listos_postgres as inbox
from tests.business.receipt_stub import receipt_date
from tests.tax_id_support import business_cedula, business_rnc

people = inbox.people
rig = inbox.rig
pytestmark = [*inbox.pytestmark, pytest.mark.usefixtures("receipt_parts_on")]

SWITCH = "CUADRAO_BUSINESS_RECEIPT_PARTS_ENABLED"


def _join(world, ids, *, key=None, headers=None):
    return world.client.post(
        f"{inbox.API}/business/drafts/join",
        json={"draft_ids": ids},
        headers={
            **(headers or world.alice.headers),
            "Idempotency-Key": key or str(uuid4()),
        },
    )


def _separate(world, draft_id, *, headers=None):
    return world.client.post(
        f"{inbox.API}/business/drafts/{draft_id}/separate",
        headers={
            **(headers or world.alice.headers),
            "Idempotency-Key": str(uuid4()),
        },
    )


def _add(world, draft, content, *, key=None, headers=None, media_type="image/png"):
    return world.client.post(
        f"{inbox.API}/business/drafts/{draft}/parts",
        files={"file": ("segunda." + media_type.split("/")[-1], content, media_type)},
        headers={
            **(headers or world.alice.headers),
            "Idempotency-Key": key or str(uuid4()),
        },
    )


def _read_again(world, receipt_id, *, headers=None):
    return world.client.post(
        f"{inbox.API}/business/receipts/{receipt_id}/prepare",
        headers={
            **(headers or world.alice.headers),
            "X-Extraction-Consent": "true",
            "Idempotency-Key": str(uuid4()),
        },
    )


def _dossier(world, draft_id, headers=None):
    return inbox._get(world, f"/business/drafts/{draft_id}/dossier", headers)


def _command(world, draft_id, action):
    response = world.client.post(
        f"{inbox.API}/business/drafts/{draft_id}/{action}",
        json={},
        headers={**world.alice.headers, "Idempotency-Key": str(uuid4())},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _rows(world):
    return inbox._get(world, "/business/receipts", view="all")["items"]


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
    """Two halves of one paper, each read alone: one found no RNC, the other
    no comprobante."""

    def half(byte, missing):
        inbox._set_read(world, 21, {missing: None})
        return inbox._upload(world, inbox.RECEIPT + bytes([byte])).json()["id"]

    first = half(1, "rnc")
    second = half(2, "ncf")
    return (first, second), tuple(
        inbox._named_draft(world, row) for row in (first, second)
    )


def _fiscal(dossier, field):
    return ((dossier["facts"]["fiscal"] or {}).get(field) or {}).get("value")


def _part_actions(dossier):
    return [
        revision["part_change"]["action"]
        for revision in dossier["history"]
        if revision["part_change"]
    ]


def _reading(world, receipt_id):
    """The inbox row's Leyendo flag and the inbox count of reads that run."""

    page = inbox._get(world, "/business/receipts", view="inbox")
    [row] = [item for item in page["items"] if item["id"] == receipt_id]
    return row["bandeja"]["leyendo"], page["activity"]["reading_count"]


def _flags(dossier):
    return dossier["add_part_available"], dossier["separate_available"]


def _refused(response, status, code):
    assert response.status_code == status, response.text
    assert code in response.text, response.text


def test_joining_reads_both_files_once_and_that_reading_is_the_record(rig):
    receipts, drafts = _pair(rig)
    first, second = receipts
    kept = drafts[0]
    before = list(rig.stub.calls)
    inbox._set_read(rig, 77, {})
    key = str(uuid4())

    response = _join(rig, [drafts[1], kept], key=key)
    assert response.status_code == 200, response.text
    assert response.json()["draft_id"] == kept
    assert _join(rig, [drafts[1], kept], key=key).status_code == 200

    # One request read the two files; neither was read alone again.
    assert rig.stub.calls == [*before, second]
    got = _dossier(rig, kept)
    assert [(p["receipt_id"], p["read_state"]) for p in got["parts"]] == [
        (first, "read"),
        (second, "read"),
    ]
    assert (_fiscal(got, "rnc"), _fiscal(got, "ncf")) == (inbox.SUPPLIER, "B0100000077")
    assert [(row["id"], row["part_count"]) for row in _rows(rig)] == [(first, 2)]
    assert inbox._label(rig, first) == "ready"
    assert inbox._counts(rig) == (1, 0)
    assert _indexed(rig) == {first}
    assert _part_actions(got) == ["joined"]


def test_a_repeat_of_a_joined_record_points_at_the_file_bandeja_shows(rig):
    receipts, drafts = _pair(rig)
    kept = drafts[0]
    inbox._set_read(rig, 77, {})
    assert _join(rig, [drafts[1], kept]).json()["draft_id"] == kept
    # Storage now holds the joined part before the record's own file: no
    # storage or plan order may choose which file the repeat points at.
    with inbox.Connection.connect(inbox.shared.DSN) as db:
        db.execute(
            "update public.business_draft_sources set created_at=created_at"
            " where draft_id=%s and not receipt_part",
            (kept,),
        )
    inbox._set_read(rig, 77, {"ncf": "B0100000079"})
    repeat = inbox._upload(rig, inbox.RECEIPT + b"same facts as the joined purchase").json()["id"]

    rows = {row["id"]: row for row in _rows(rig)}
    assert set(rows) == {receipts[0], repeat}
    assert rows[repeat]["attention"] == "duplicate"
    assert rows[repeat]["duplicate_of"] == receipts[0], (rows[repeat]["duplicate_of"], receipts)


def test_no_value_of_an_earlier_reading_stays_and_a_typed_one_does(rig):
    first, second = inbox._read(rig), inbox._read(rig)
    kept, other = (inbox._named_draft(rig, receipt) for receipt in (first, second))
    assert _fiscal(_dossier(rig, kept), "ncf") is not None
    inbox._review(
        rig,
        inbox._named(rig, first),
        {"facts": inbox._known({"counterparty": "Nombre humano sintético"})},
    )
    # The reading of both files finds no RNC and no comprobante.
    inbox._set_read(rig, 78, {"rnc": None, "ncf": None})

    assert _join(rig, [kept, other]).status_code == 200

    got = _dossier(rig, kept)
    assert got["facts"]["counterparty"]["value"] == "Nombre humano sintético"
    assert (_fiscal(got, "rnc"), _fiscal(got, "ncf")) == (None, None)


def test_the_reading_of_both_files_goes_by_the_number_a_person_corrected(rig):
    """The reader took a comprobante the Business issued for an ordinary one.
    A person corrected its number, so the joined read is a purchase from the
    seller and not a sale."""

    own, seller = business_rnc(), business_cedula()
    sides = {"rnc": own, "buyer_rnc": seller, "buyer_name": "Vendedora sintética"}
    first, second = inbox._read(rig, sides), inbox._read(rig)
    kept, other = (inbox._named_draft(rig, receipt) for receipt in (first, second))
    inbox._fiscal(rig, inbox._named(rig, first), ncf="B1100000001")
    with inbox.Connection.connect(inbox.shared.DSN) as db:
        db.execute(
            "update public.spaces set business_rnc=%s, business_tax_id_type='rnc'"
            " where id=%s",
            (own, rig.alice.space_id),
        )
    inbox._set_read(rig, 80, sides)

    assert _join(rig, [kept, other]).status_code == 200

    got = _dossier(rig, kept)
    assert (got["document_type"], _fiscal(got, "ncf")) == ("recibo", "B1100000001")
    assert _fiscal(got, "rnc") == seller
    assert got["facts"]["counterparty"]["value"] == "Vendedora sintética"


def test_the_record_a_person_edited_is_the_one_kept(rig):
    receipts, drafts = _pair(rig)
    inbox._review(
        rig,
        inbox._named(rig, receipts[1]),
        {"facts": inbox._known({"counterparty": "Nombre humano sintético"})},
    )
    inbox._set_read(rig, 79, {})

    response = _join(rig, list(drafts))

    assert response.status_code == 200, response.text
    assert response.json()["draft_id"] == drafts[1]
    got = _dossier(rig, drafts[1])
    assert got["facts"]["counterparty"]["value"] == "Nombre humano sintético"
    assert rig.stub.calls[-1] == receipts[0]


def test_a_failed_read_of_the_pair_keeps_the_record_and_is_asked_again(rig):
    receipts, drafts = _pair(rig)
    kept = drafts[0]
    original = _dossier(rig, kept)["facts"]
    rig.stub.failure = "document_extraction_failed"

    assert _join(rig, list(drafts)).status_code == 200

    failed = _dossier(rig, kept)
    assert failed["facts"] == original
    assert [(p["read_state"], p["retry_available"]) for p in failed["parts"]] == [
        ("read", False),
        ("cant_read", True),
    ]
    assert _flags(failed) == (False, True)
    assert inbox._label(rig, receipts[0]) == "needs_attention"

    inbox._set_read(rig, 80, {})
    assert _read_again(rig, receipts[1]).status_code == 200

    read = _dossier(rig, kept)
    assert [(p["read_state"], p["retry_available"]) for p in read["parts"]] == [
        ("read", False),
        ("read", False),
    ]
    assert _fiscal(read, "ncf") == "B0100000080"
    assert rig.stub.calls[-2:] == [receipts[1], receipts[1]]


def test_no_accept_takes_a_joined_record_until_its_one_read_lands(rig):
    receipts, drafts = _pair(rig)
    kept = drafts[0]
    rig.stub.failure = "document_extraction_failed"
    assert _join(rig, list(drafts)).status_code == 200
    item = inbox._named(rig, receipts[0])
    # Every gap the dossier lists is one a person may accept over.
    shown = _dossier(rig, kept)
    gaps = shown["listo_gaps"]
    assert "check_details" in gaps and set(gaps) == set(shown["confirmable"]), gaps

    # Alone, naming every gap the dossier shows, and in a Listos list.
    alone = inbox._approve_alone(rig, item)
    _refused(alone, 422, "not_listo")
    assert alone.json()["context"]["gaps"] == ["blocked"]
    assert inbox._results(inbox._approve_many(rig, [item])) == [("refused", "not_listo")]
    assert inbox._money(rig) == 0

    rig.stub.failure = None
    inbox._set_read(rig, 88, {})
    assert _read_again(rig, receipts[1]).status_code == 200
    assert inbox._approve_alone(rig, inbox._named(rig, receipts[0])).status_code == 200
    assert inbox._money(rig) == 1


def test_a_reading_that_is_refused_keeps_the_record_and_offers_no_other_read(rig):
    receipts, drafts = _pair(rig)
    kept = drafts[0]
    original = _dossier(rig, kept)["facts"]
    inbox._set_read(rig, 81, {})
    rig.stub.readable = False

    assert _join(rig, list(drafts)).status_code == 200

    got = _dossier(rig, kept)
    assert got["facts"] == original
    assert [(p["read_state"], p["retry_available"]) for p in got["parts"]] == [
        ("read", False),
        ("cant_read", False),
    ]
    assert _flags(got) == (False, True)


def test_separating_puts_both_records_back_as_they_were(rig):
    receipts, drafts = _pair(rig)
    kept, other = drafts
    originals = [_dossier(rig, key) for key in drafts]
    labels = [inbox._label(rig, receipt) for receipt in receipts]
    inbox._set_read(rig, 82, {})
    assert _join(rig, list(drafts)).status_code == 200
    assert _fiscal(_dossier(rig, kept), "ncf") == "B0100000082"
    inbox._review(
        rig,
        inbox._named(rig, receipts[0]),
        {"facts": inbox._known({"counterparty": "Nombre humano sintético"})},
    )
    assert _dossier(rig, kept)["hand_edits"]
    calls = list(rig.stub.calls)

    response = _separate(rig, kept)

    assert response.status_code == 200, response.text
    for key, receipt, original in zip(drafts, receipts, originals, strict=True):
        got = _dossier(rig, key)
        assert got["facts"] == original["facts"]
        assert got["document_type"] == original["document_type"]
        assert got["listo_gaps"] == original["listo_gaps"]
        assert [part["receipt_id"] for part in got["parts"]] == [receipt]
        assert _part_actions(got) == ["joined", "separated"]
    lost = [
        revision["part_change"]["hand_edits_lost"]
        for revision in _dossier(rig, kept)["history"]
        if (revision["part_change"] or {}).get("action") == "separated"
    ]
    assert lost == [True]
    assert sorted((row["id"], row["part_count"]) for row in _rows(rig)) == sorted(
        (receipt, 1) for receipt in receipts
    )
    assert [inbox._label(rig, receipt) for receipt in receipts] == labels
    assert _indexed(rig) == set(receipts)
    assert inbox._counts(rig) == (0, 2)
    # Each file kept its own reading: nothing is read to separate them.
    assert rig.stub.calls == calls
    assert _dossier(rig, other)["facts"] == originals[1]["facts"]


def test_an_added_file_is_read_with_the_record_once_and_alone_when_separated(rig):
    first = inbox._read(rig, {"rnc": None})
    kept = inbox._named_draft(rig, first)
    original = _dossier(rig, kept)["facts"]
    inbox._set_read(rig, 83, {})
    content = inbox.RECEIPT + b"parte dos"
    key = str(uuid4())

    added = _add(rig, kept, content, key=key)
    assert added.status_code == 200, added.text
    second = added.json()["receipt_id"]
    assert _add(rig, kept, content, key=key).json()["receipt_id"] == second

    assert rig.stub.calls == [first, second]
    got = _dossier(rig, kept)
    assert [(p["receipt_id"], p["read_state"]) for p in got["parts"]] == [
        (first, "read"),
        (second, "read"),
    ]
    assert _fiscal(got, "ncf") == "B0100000083"
    assert _part_actions(got) == ["added"]
    assert [(row["id"], row["part_count"]) for row in _rows(rig)] == [(first, 2)]

    # Separated, the added file is a new document: it is read now, alone.
    inbox._set_read(rig, 84, {"ncf": None})
    assert _separate(rig, kept).status_code == 200

    assert rig.stub.calls == [first, second, second]
    assert _dossier(rig, kept)["facts"] == original
    own = inbox._named_draft(rig, second)
    assert own != kept
    alone = _dossier(rig, own)
    assert [part["receipt_id"] for part in alone["parts"]] == [second]
    assert _fiscal(alone, "rnc") == inbox.SUPPLIER
    assert sorted((row["id"], row["part_count"]) for row in _rows(rig)) == sorted(
        [(first, 1), (second, 1)]
    )


@pytest.mark.parametrize("change", ["none", "separate"])
def test_a_read_of_both_files_that_ends_late_lands_only_on_a_record_still_joined(
    rig, monkeypatch, change
):
    from tests import document_reads_support as reads

    receipts, drafts = _pair(rig)
    kept = drafts[0]
    originals = [_dossier(rig, key)["facts"] for key in drafts]
    inbox._set_read(rig, 85, {})
    calls = list(rig.stub.calls)
    waiting = []

    async def remember(*args):
        waiting.append(args)

    with monkeypatch.context() as paused:
        paused.setattr(reads, "read_receipt", remember)
        assert _join(rig, list(drafts)).status_code == 200
    assert len(waiting) == 1
    pending = _dossier(rig, kept)
    assert pending["facts"] == originals[0]
    assert [p["read_state"] for p in pending["parts"]] == ["read", "reading"]
    assert _flags(pending) == (False, True)
    assert inbox._label(rig, receipts[0]) == "reading"
    assert _reading(rig, receipts[0]) == (True, 1)

    if change == "separate":
        assert _separate(rig, kept).status_code == 200
    asyncio.run(reads.read_receipt(*waiting[0]))

    if change == "separate":
        assert [_dossier(rig, key)["facts"] for key in drafts] == originals
        assert rig.stub.calls == calls
    else:
        assert _fiscal(_dossier(rig, kept), "ncf") == "B0100000085"
        assert rig.stub.calls == [*calls, receipts[1]]


def test_any_open_record_with_one_file_can_be_joined_whatever_its_read_left(rig):
    clean = inbox._read(rig)
    cut_off = inbox._read(rig)
    kept_from_qr = inbox._read(rig)
    credit_note = inbox._read(rig, {"ncf": "B0400000002"})
    with inbox.Connection.connect(inbox.shared.DSN) as db:
        for receipt, code in (
            (cut_off, "incomplete_extraction"),
            (kept_from_qr, "document_answer_cut_off"),
        ):
            db.execute(
                "update public.financial_document_extractions"
                " set draft=draft || %s where connection_id=%s",
                (inbox.Jsonb({"status": "needs_attention", "error_code": code}), receipt),
            )
    rig.stub.failure = "encrypted_document"
    unread = inbox._upload(rig, inbox.RECEIPT + b"\xa3").json()["id"]
    assert inbox._label(rig, unread) == "cant_read"

    offered = {row["id"]: row["join_available"] for row in _rows(rig)}

    assert offered == {
        clean: True,
        cut_off: True,
        kept_from_qr: False,
        credit_note: False,
        unread: False,
    }
    for receipt in (clean, cut_off, kept_from_qr, credit_note):
        draft = inbox._named_draft(rig, receipt)
        assert _dossier(rig, draft)["add_part_available"] is offered[receipt]
    clean_draft, cut_draft = (inbox._named_draft(rig, r) for r in (clean, cut_off))
    for receipt in (kept_from_qr, credit_note):
        other = inbox._named_draft(rig, receipt)
        _refused(_join(rig, [clean_draft, other]), 422, "business_parts_unavailable")
        _refused(
            _add(rig, other, inbox.RECEIPT + b"otra parte"),
            422,
            "business_parts_unavailable",
        )
    inbox._set_read(rig, 86, {})
    assert _join(rig, [clean_draft, cut_draft]).status_code == 200


def test_a_record_from_a_sender_nobody_verified_cannot_be_joined(rig, monkeypatch):
    runtime, receipt, _ = inbox._delivered(rig, monkeypatch, inbox.RECEIPT + b"\xa7")
    other = inbox._named_draft(rig, inbox._read(rig))
    draft = inbox._named_draft(rig, receipt)
    assert inbox._row(rig, receipt)["join_available"]

    [rule] = runtime.store.list_senders(rig.alice.space_id)
    runtime.store.remove_sender(rig.alice.space_id, rule.id)

    assert not inbox._row(rig, receipt)["join_available"]
    assert not _dossier(rig, draft)["add_part_available"]
    _refused(_join(rig, [other, draft]), 422, "business_parts_unavailable")


def test_join_refusals_are_explicit_and_a_record_takes_two_files_at_most(rig):
    receipts, drafts = _pair(rig)
    first, second = drafts
    third = inbox._named_draft(rig, inbox._read(rig))
    for chosen in ([first], [first, first], [first, second, third]):
        _refused(_join(rig, chosen), 422, "business_parts_two_distinct_required")
    _refused(_separate(rig, first), 422, "business_parts_two_files_required")
    inbox._set_read(rig, 87, {})
    assert _join(rig, list(drafts)).status_code == 200
    calls = list(rig.stub.calls)

    assert not inbox._row(rig, receipts[0])["join_available"]
    assert _flags(_dossier(rig, first)) == (False, True)
    _refused(_join(rig, [first, third]), 422, "business_parts_unavailable")
    _refused(
        _add(rig, first, inbox.RECEIPT + b"tercera"), 422, "business_parts_unavailable"
    )

    assert inbox._approve_alone(rig, inbox._named(rig, receipts[0])).status_code == 200
    assert _flags(_dossier(rig, first)) == (False, False)
    for answer in (
        _join(rig, [first, third]),
        _separate(rig, first),
        _add(rig, first, inbox.RECEIPT + b"rechazado"),
    ):
        _refused(answer, 422, "business_parts_record_not_open")
    assert rig.stub.calls == calls


def test_the_switch_off_removes_the_actions_and_refuses_the_routes(rig, monkeypatch):
    receipts, drafts = _pair(rig)
    third = inbox._read(rig)
    third_draft = inbox._named_draft(rig, third)
    inbox._set_read(rig, 88, {})
    assert _join(rig, list(drafts)).status_code == 200
    assert inbox._get(rig, "/business/workspace")["receipt_parts_available"] is True
    assert inbox._row(rig, third)["join_available"]
    calls = list(rig.stub.calls)

    monkeypatch.setenv(SWITCH, "false")

    assert inbox._get(rig, "/business/workspace")["receipt_parts_available"] is False
    assert not any(row["join_available"] for row in _rows(rig))
    assert _flags(_dossier(rig, third_draft)) == (False, False)
    # A record joined before stays joined; nothing offers to change it.
    joined = _dossier(rig, drafts[0])
    assert [part["receipt_id"] for part in joined["parts"]] == list(receipts)
    assert _flags(joined) == (False, False)
    for answer in (
        _join(rig, [third_draft, drafts[0]]),
        _separate(rig, drafts[0]),
        _add(rig, third_draft, inbox.RECEIPT + b"apagado"),
    ):
        _refused(answer, 404, "business_receipt_parts_unavailable")
    assert rig.stub.calls == calls


def test_reading_off_hides_unir_and_agregar_and_keeps_separar(rig):
    receipts, drafts = _pair(rig)
    third = inbox._read(rig)
    third_draft = inbox._named_draft(rig, third)
    inbox._set_read(rig, 89, {})
    assert _join(rig, list(drafts)).status_code == 200
    originals = _dossier(rig, third_draft)["facts"]
    calls = list(rig.stub.calls)

    assert inbox._reading(rig, False).status_code == 200

    assert not any(row["join_available"] for row in _rows(rig))
    assert _flags(_dossier(rig, third_draft)) == (False, False)
    assert _flags(_dossier(rig, drafts[0])) == (False, True)
    _refused(_join(rig, [third_draft, drafts[0]]), 422, "business_parts_unavailable")
    _refused(
        _add(rig, third_draft, inbox.RECEIPT + b"sin lectura"),
        422,
        "business_parts_unavailable",
    )
    assert _dossier(rig, third_draft)["facts"] == originals
    assert _separate(rig, drafts[0]).status_code == 200
    assert rig.stub.calls == calls


@pytest.mark.parametrize("role", ["admin", "editor", "viewer"])
def test_only_members_who_prepare_change_parts_and_every_member_reads_them(rig, role):
    receipts, drafts = _pair(rig)
    kept = drafts[0]
    with inbox.Connection.connect(inbox.shared.DSN) as db:
        db.execute(
            "update public.business_client_grants set business_role=%s where id=%s",
            (role, rig.grant_a),
        )
    member = inbox.scope._as(rig.bob, rig.grant_a)
    may = role != "viewer"
    inbox._set_read(rig, 90, {})

    assert _join(rig, list(drafts), headers=rig.bob.headers).status_code == 404
    assert inbox._row(rig, receipts[0], member)["join_available"] is may
    assert _dossier(rig, kept, member)["add_part_available"] is may
    answer = _join(rig, list(drafts), headers=member)
    if not may:
        assert answer.status_code == 403, answer.text
        denied = _add(rig, kept, inbox.RECEIPT + b"solo lectura", headers=member)
        assert denied.status_code == 403, denied.text
        answer = _join(rig, list(drafts))
    assert answer.status_code == 200, answer.text

    visible = _dossier(rig, kept, member)
    assert [part["receipt_id"] for part in visible["parts"]] == list(receipts)
    assert _flags(visible) == (False, may)
    separated = _separate(rig, kept, headers=member)
    assert separated.status_code == (200 if may else 403), separated.text


def test_deleting_a_joined_record_leaves_one_row_and_purging_it_takes_both_files(rig):
    receipts, drafts = _pair(rig)
    kept, retired = drafts
    inbox._set_read(rig, 91, {})
    assert _join(rig, list(drafts)).status_code == 200

    _command(rig, kept, "delete")

    assert [
        (row["id"], row["part_count"], row["bandeja_group"]["group"])
        for row in _rows(rig)
    ] == [(receipts[0], 2, "eliminados")]

    _command(rig, kept, "restore")
    restored = _dossier(rig, kept)
    assert restored["review_state"] == "open"
    assert [part["receipt_id"] for part in restored["parts"]] == list(receipts)
    assert _fiscal(restored, "ncf") == "B0100000091"

    _command(rig, kept, "delete")
    _command(rig, kept, "purge")

    assert _rows(rig) == []
    assert _indexed(rig) == set()
    with inbox.Connection.connect(inbox.shared.DSN) as db:
        assert db.execute(
            "select count(*) from public.financial_import_events where id=any(%s::uuid[])",
            ([kept, retired],),
        ).fetchone() == (0,)
        assert db.execute(
            "select count(*) from public.financial_document_extractions"
            " where connection_id=any(%s::uuid[])",
            (list(receipts),),
        ).fetchone() == (0,)


def test_a_file_the_business_already_holds_is_not_added_again(rig):
    receipts, drafts = _pair(rig)
    calls = list(rig.stub.calls)

    answer = _add(rig, drafts[0], inbox.RECEIPT + bytes([2]))

    _refused(answer, 422, "business_parts_file_already_linked")
    assert _indexed(rig) == set(receipts)
    assert [_dossier(rig, draft)["parts"][0]["receipt_id"] for draft in drafts] == list(
        receipts
    )
    assert rig.stub.calls == calls


def test_search_by_the_second_filename_finds_the_joined_record_then_its_own(rig):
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
    inbox._set_read(rig, 92, {})
    assert _join(rig, [kept, other]).status_code == 200

    def found():
        groups = inbox._get(rig, "/business/search", q="imagen-lateral.png")["groups"]
        return [
            (row["receipt_id"], row["draft_id"])
            for group in groups
            if group["kind"] == "documents"
            for row in group["rows"]
        ]

    assert found() == [(first, kept)]
    assert _separate(rig, kept).status_code == 200
    assert found() == [(second, other)]


def test_each_part_command_is_one_activity_entry_and_one_registros_row(rig):
    receipts, drafts = _pair(rig)
    inbox._set_read(rig, 93, {})
    key = str(uuid4())
    for _ in range(2):
        assert _join(rig, list(drafts), key=key).status_code == 200
    assert _separate(rig, drafts[0]).status_code == 200
    inbox._set_read(rig, 94, {})
    content = inbox.RECEIPT + b"otra foto"
    key = str(uuid4())
    for _ in range(2):
        assert _add(rig, drafts[0], content, key=key).status_code == 200

    events = inbox._get(rig, "/business/activity")["items"]
    assert [
        event["action"]
        for event in events
        if event["action"] in {"add_part", "join_parts", "separate_parts"}
    ] == ["add_part", "separate_parts", "join_parts"]
    assert inbox._approve_alone(rig, inbox._named(rig, receipts[0])).status_code == 200
    result = rig.client.post(
        f"{inbox.API}/business/reports/query", json={}, headers=rig.alice.headers
    )
    assert result.status_code == 200, result.text
    assert len(result.json()["items"]) == 1


def test_export_of_open_drafts_keeps_both_files_and_only_the_joined_record(rig):
    import json

    from tests.test_business_export_postgres import unpack

    receipts, drafts = _pair(rig)
    inbox._set_read(rig, 95, {})
    assert _join(rig, list(drafts)).status_code == 200
    response = rig.client.get(
        f"{inbox.API}/business/exports",
        params={"start": receipt_date(), "end": receipt_date()},
        headers=rig.alice.headers,
    )
    assert response.status_code == 200, (
        response.text[:400] if not response.is_success else ""
    )
    manifest = json.loads(unpack(response.content)["manifest.json"])
    assert [row["draft_id"] for row in manifest["unresolved_drafts"]] == [drafts[0]]
    assert len(manifest["sources"]) == len(receipts)


def test_a_read_the_day_limit_holds_stays_joined_and_lands_the_next_day(
    rig, monkeypatch
):
    from datetime import timedelta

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
    clock.now += timedelta(seconds=1)
    before = _dossier(rig, kept)["facts"]
    inbox._set_read(rig, 96, {})

    response = _add(rig, kept, inbox.RECEIPT + b"parte en espera")

    assert response.status_code == 200, response.text
    receipt = response.json()["receipt_id"]
    held = _dossier(rig, kept)
    assert held["facts"] == before
    assert [(p["receipt_id"], p["read_state"], p["retry_available"]) for p in held["parts"]] == [
        (first, "read", False),
        (receipt, "held_day", False),
    ]
    assert _flags(held) == (False, True)
    assert inbox._label(rig, first) == "reading"
    assert _reading(rig, first) == (False, 0)
    assert rig.stub.calls == [first]

    every = documents.store.refused_before
    monkeypatch.setattr(
        documents.store,
        "refused_before",
        lambda **q: [r for r in every(**q) if r[0] == rig.alice.id],
    )
    clock.now = clock.after_midnight
    assert ReadResume(documents).run(clock())["requeued"] == 1
    asyncio.run(read_receipt(documents, rig.alice.id, receipt))

    landed = _dossier(rig, kept)
    assert [p["read_state"] for p in landed["parts"]] == ["read", "read"]
    assert _fiscal(landed, "ncf") == "B0100000096"
    assert rig.stub.calls == [first, receipt]


def _pdf(pages: int, shade: int) -> bytes:
    target = BytesIO()
    Image.new("RGB", (100, 100), (shade, shade, shade)).save(
        target,
        format="PDF",
        save_all=True,
        append_images=[Image.new("RGB", (100, 100), "white") for _ in range(pages - 1)],
    )
    return target.getvalue()


def _pdf_record(rig, pages, shade):
    inbox._set_read(rig, next(rig.reads), {})
    uploaded = rig.client.post(
        f"{inbox.API}/business/receipts",
        content=_pdf(pages, shade),
        headers={
            **rig.alice.headers,
            "Content-Type": "application/pdf",
            "Idempotency-Key": str(uuid4()),
            "X-Document-Filename": "factura.pdf",
        },
    )
    assert uploaded.status_code == 200, uploaded.text
    return inbox._named_draft(rig, uploaded.json()["id"])


@pytest.mark.parametrize("second_pages", [1, 2], ids=["at-limit", "one-over"])
@pytest.mark.parametrize("command", ["add", "join"])
def test_the_two_files_share_the_one_page_limit(rig, monkeypatch, command, second_pages):
    monkeypatch.setenv("CUADRAO_DOCUMENT_EXTRACTION_MAX_PAGES", "3")
    first = _pdf_record(rig, 2, 30)
    if command == "join":
        second = _pdf_record(rig, second_pages, 60)
    inbox._set_read(rig, 97, {})
    calls = len(rig.stub.calls)
    rows = len(_rows(rig))

    if command == "join":
        result = _join(rig, [first, second])
    else:
        result = _add(
            rig, first, _pdf(second_pages, 60), media_type="application/pdf"
        )

    if second_pages == 1:
        assert result.status_code == 200, result.text
        assert len(_dossier(rig, first)["parts"]) == 2
        assert len(rig.stub.calls) == calls + 1
    else:
        _refused(result, 422, "document_page_limit")
        assert len(_dossier(rig, first)["parts"]) == 1
        assert len(_rows(rig)) == rows
        assert len(rig.stub.calls) == calls


def test_a_part_is_only_a_type_the_workspace_offers_for_parts(rig):
    drafts = [_pdf_record(rig, 1, shade) for shade in (30, 40, 50)]
    limits = inbox._get(rig, "/business/workspace")["receipt_limits"]
    allowed = ["application/pdf", "image/jpeg", "image/png"]
    assert limits["part_media_types"] == allowed

    for mime in set(limits["media_types"]).difference(allowed) | {"image/webp"}:
        _refused(
            _add(rig, drafts[0], b"documento sintetico", media_type=mime),
            415,
            "document_media_type_unsupported",
        )
    assert len(_dossier(rig, drafts[0])["parts"]) == 1

    for draft, mime in zip(drafts, allowed, strict=True):
        picture = BytesIO()
        Image.new("RGB", (20, 20), "white").save(picture, mime.split("/")[1])
        inbox._set_read(rig, next(rig.reads), {})
        added = _add(rig, draft, picture.getvalue(), media_type=mime)
        assert added.status_code == 200, added.text


def test_the_new_columns_grant_no_client_access(rig):
    with inbox.Connection.connect(inbox.shared.DSN) as db:
        for table, field in (
            ("business_draft_sources", "receipt_part"),
            ("business_draft_sources", "part_restore"),
            ("business_draft_revisions", "part_change"),
            ("financial_document_extractions", "pair_read"),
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
