"""The receipt and dossier advertise the same part actions the routes allow."""

from uuid import uuid4

from tests import test_business_listos_postgres as inbox
from tests.test_business_receipt_parts_postgres import (
    _add,
    _dossier,
    _join,
    _pair,
    _separate,
)

people = inbox.people
rig = inbox.rig
pytestmark = inbox.pytestmark


def flags(dossier):
    return tuple(dossier[key] for key in ("add_part_available", "separate_available"))


def test_flags_describe_one_and_two_parts_and_accepted_records(rig):
    receipts, drafts = _pair(rig)
    first, second = drafts
    assert all(inbox._row(rig, receipt)["join_available"] for receipt in receipts)
    assert flags(_dossier(rig, first)) == (True, False)
    assert "business_parts_two_files_required" in _separate(rig, first).text
    ready = inbox._read(rig)
    assert not inbox._row(rig, ready)["join_available"]
    ready_draft = inbox._named_draft(rig, ready)
    assert (
        "business_parts_read_attention_required" in _join(rig, [first, ready_draft]).text
    )
    assert _join(rig, list(drafts)).status_code == 200
    assert not inbox._row(rig, receipts[0])["join_available"]
    assert flags(_dossier(rig, first)) == (False, True)
    assert not _dossier(rig, first)["hand_edits"]
    assert (
        "business_parts_one_file_required"
        in _add(rig, first, inbox.RECEIPT + b"third").text
    )
    assert inbox._approve_alone(rig, inbox._named(rig, receipts[0])).status_code == 200
    assert flags(_dossier(rig, first)) == (False, False)
    assert "business_parts_record_not_open" in _separate(rig, first).text


def test_viewer_gets_no_part_actions_from_the_same_record(rig):
    receipts, drafts = _pair(rig)
    first = drafts[0]
    with inbox.Connection.connect(inbox.shared.DSN) as db:
        db.execute(
            "update public.business_client_grants set business_role='viewer' where id=%s",
            (rig.grant_a,),
        )
    headers = inbox.scope._as(rig.bob, rig.grant_a)
    assert not inbox._row(rig, receipts[0], headers)["join_available"]
    assert flags(inbox._get(rig, f"/business/drafts/{first}/dossier", headers)) == (
        False,
        False,
    )
    assert _join(rig, list(drafts), headers=headers).status_code == 403
    assert _add(rig, first, inbox.RECEIPT + b"viewer", headers=headers).status_code == 403
    assert _join(rig, list(drafts)).status_code == 200
    assert flags(inbox._get(rig, f"/business/drafts/{first}/dossier", headers)) == (
        False,
        False,
    )
    assert (
        rig.client.post(
            f"{inbox.API}/business/drafts/{first}/separate",
            headers={**headers, "Idempotency-Key": str(uuid4())},
        ).status_code
        == 403
    )
