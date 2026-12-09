"""Each original owns its printed lines; disagreement is not a draft correction."""

from tests import test_business_receipt_parts_postgres as parts
from tests.test_business_servicios_bienes_postgres import LABOR, PARTS

people = parts.people
rig = parts.rig
pytestmark = parts.pytestmark


def test_divergent_original_breakdowns_do_not_supply_a_606_split_or_a_correction(rig):
    ids = []
    for ix, goods, services, missing in (
        (1, "700.00", "300.00", "ncf"),
        (2, "400.00", "600.00", "rnc"),
    ):
        parts.inbox._set_read(
            rig,
            21,
            {
                missing: None,
                "subtotal": "1000.00",
                "receipt_kind": "mixed",
                "items": [{**LABOR, "total": services}, {**PARTS, "total": goods}],
            },
        )
        response = parts.inbox._upload(rig, parts.inbox.RECEIPT + bytes([ix]))
        assert response.status_code == 200, response.text
        ids.append(parts.inbox._named_draft(rig, response.json()["id"]))

    originals = [parts._dossier(rig, key)["facts"]["lines"] for key in ids]
    assert all(lines["state"] == "known" for lines in originals)
    assert originals[0]["value"] != originals[1]["value"]
    response = parts._join(rig, ids)
    assert response.status_code == 200, response.text
    joined = parts._dossier(rig, ids[0])
    assert joined["facts"]["lines"]["value"] is None
    assert (joined["dgii"]["goods_amount"], joined["dgii"]["services_amount"]) == (
        None,
        None,
    )
    assert not any(flag.get("field") == "lines" for flag in joined["review_flags"])
    assert all(
        "lines" not in change[field]
        for change in (
            revision["part_change"]
            for revision in joined["history"]
            if revision["part_change"]
        )
        for field in ("filled", "mismatched")
    )
    assert parts._separate(rig, ids[0]).status_code == 200
    assert [parts._dossier(rig, key)["facts"]["lines"] for key in ids] == originals
    assert len(rig.stub.calls) == 2
