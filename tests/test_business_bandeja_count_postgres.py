"""Over HTTP, on the real app, Auth and Postgres: the export preview's Bandeja
notice and the month close count the documents the Bandeja lists, a receipt in
every group and label among them, exactly as when they read the whole list."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone

import pytest
from argus.api import business_receipt_activity
from argus.domain.business import reporting_file
from psycopg import Connection

from tests import test_financial_accounts_postgres as shared
from tests.business.receipt_stub import receipt_day, receipt_purchase
from tests.business.test_business_api import RECEIPT
from tests.business_list_mix import _act
from tests.business_list_old_path import _bandeja_days
from tests.document_reads_support import leave_reads_waiting
from tests.test_business_bandeja_labels_postgres import _accepting, _SpentBudget
from tests.test_business_listos_postgres import (  # noqa: F401
    _get,
    _named,
    _read,
    people,
    pytestmark,
    rig,
)
from tests.test_business_reading_setting_postgres import _reading, _upload
from tests.test_business_scope_switch_routes_postgres import API, _note

#: The one instant both reads export at: the preview names its files to the
#: minute of the transaction it reads in.
EXPORTED_AT = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
PREVIEW = {"schema_version": 2, "filters": {"record_families": ["purchase"]}}


def _answers(rig) -> tuple[dict, dict]:  # noqa: ANN001, F811
    preview = rig.client.post(
        f"{API}/business/reports/export/preview",
        json={"report": PREVIEW},
        headers=rig.alice.headers,
    )
    assert preview.status_code == 200, preview.text
    return preview.json(), _get(rig, "/business/month-close", month=f"{receipt_day():%Y-%m}")


def test_the_notice_counts_what_the_bandeja_lists(rig, monkeypatch) -> None:  # noqa: ANN001, F811
    # A legacy receipt dismissed with no deleted mark: only an upload nobody
    # read can be left that way.
    assert _reading(rig, False).status_code == 200
    dismissed = _upload(rig, RECEIPT + b"\xc2").json()["id"]
    with Connection.connect(shared.DSN) as db:
        db.execute(
            "update public.financial_document_extractions"
            " set draft=jsonb_set(draft,'{status}','\"dismissed\"') where connection_id=%s",
            (dismissed,),
        )
    assert _reading(rig, True).status_code == 200
    ids = {kind: _read(rig) for kind in ("listo", "accepted", "deleted", "restored")}
    ids["accepting"] = _read(rig)
    ids["no_ncf"] = _read(rig, {"ncf": None})
    ids["sale"] = _read(rig)
    for kind, actions in (
        ("accepted", ("approve",)),
        ("deleted", ("delete",)),
        ("restored", ("delete", "restore")),
        ("sale", ("venta",)),
    ):
        for action in actions:
            _act(rig, rig.alice, ids[kind], action)
    _accepting(_named(rig, ids["accepting"])["draft_id"])
    rig.stub.details = {**rig.stub.details, "ncf": "B0100000094"}
    rig.stub.rows = [
        {**receipt_purchase(), "amount": "100.00"},
        {**receipt_purchase(), "amount": "200.00"},
    ]
    ids["several"] = _upload(rig, RECEIPT + b"\xc0").json()["id"]
    rig.stub.failure = "encrypted_document"
    ids["unreadable"] = _upload(rig, RECEIPT + b"\xc1").json()["id"]
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(rig.documents, "read_budget", _SpentBudget())
        ids["held"] = _upload(rig, RECEIPT + b"\xc3").json()["id"]
    assert _note(rig, rig.alice, "Pagué 850 en Ferretería Prueba").status_code == 200
    leave_reads_waiting(monkeypatch)
    ids["reading"] = _upload(rig, RECEIPT + b"\xc4").json()["id"]

    listed = {
        row["id"]: (row["attention"], row["bandeja_group"])
        for row in _get(rig, "/business/receipts", view="all")["items"]
    }
    labels = {
        kind: (listed[i][1]["group"], listed[i][1]["label"])
        for kind, i in ids.items()
        if i in listed
    }
    assert labels == {
        "listo": ("listo", "ready"),
        "accepted": (None, "accepted"),
        "deleted": ("eliminados", None),
        "restored": ("listo", "ready"),
        "accepting": ("listo", "ready"),
        "no_ncf": ("attention", "needs_attention"),
        "sale": ("listo", "ready"),
        "several": ("attention", "needs_attention"),
        "unreadable": ("attention", "cant_read"),
        "held": ("reading", "reading"),
        "reading": ("reading", "reading"),
    }
    assert dismissed not in listed
    assert listed[ids["held"]][0] == "read_budget_day"
    assert listed[ids["unreadable"]][0] == "unreadable"

    read_export_source = reporting_file.read_export_source
    monkeypatch.setattr(
        reporting_file,
        "read_export_source",
        lambda *args, **kwargs: replace(
            read_export_source(*args, **kwargs), observed_at=EXPORTED_AT
        ),
    )
    preview, month = _answers(rig)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(business_receipt_activity, "bandeja_days", _bandeja_days)
        whole_list = _answers(rig)
    assert (preview, month) == whole_list
    # Every receipt still to review and the note; not the accepted, deleted
    # or dismissed ones.
    assert preview["bandeja_count"] == 10
    assert sum(block["documents_in_bandeja"] for block in month["currencies"]) == 10
