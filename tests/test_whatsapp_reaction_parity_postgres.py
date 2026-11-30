"""Over HTTP, on the real app, Auth and Postgres: the state a WhatsApp reaction
reads for a file is the Bandeja's own (#2562). A row in Leyendo shows 👀 and
every other row shows ✅, so WhatsApp and the app never disagree."""

from __future__ import annotations

from datetime import datetime

import pytest
from argus.domain.ingestion.whatsapp.reactions import STATES, file_state

from tests import test_business_listos_postgres as listos
from tests.business.test_business_api import RECEIPT
from tests.document_reads_support import leave_reads_waiting
from tests.test_business_listos_postgres import _label, _read
from tests.test_business_reading_setting_postgres import _reading, _upload

pytestmark = listos.pytestmark
people = listos.people
rig = listos.rig


class _SpentBudget:
    def charge(self, business_id: str, now: datetime) -> str:
        return "business_read_budget_day"


def _seen(rig, receipt_id: str) -> tuple[str | None, str | None, str]:  # noqa: ANN001
    """The Bandeja label, the reaction and the file state, read the same moment."""

    label = _label(rig, receipt_id)
    state = file_state(rig.documents, receipt_id)
    return label, STATES[state].reaction, state


def test_a_finished_read_is_check_whatever_its_gaps(rig) -> None:  # noqa: ANN001
    assert _seen(rig, _read(rig)) == ("ready", "✅", "done")
    assert _seen(rig, _read(rig, {"rnc": None})) == ("needs_attention", "✅", "done")


@pytest.mark.parametrize("failure", ["encrypted_document", "extraction_provider_failed"])
def test_a_read_that_failed_is_check_like_no_se_pudo_leer(rig, failure: str) -> None:  # noqa: ANN001
    rig.stub.failure = failure
    uploaded = _upload(rig, RECEIPT + failure.encode())
    assert uploaded.status_code == 200, uploaded.text
    assert _seen(rig, uploaded.json()["id"]) == ("cant_read", "✅", "done")


def test_a_read_the_limit_holds_keeps_eyes(rig, monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setattr(rig.documents, "read_budget", _SpentBudget())
    held = _upload(rig, RECEIPT + b"\xc2").json()["id"]
    assert _seen(rig, held) == ("reading", "👀", "read_limit")


def test_a_read_still_waiting_keeps_eyes(rig, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: ANN001
    leave_reads_waiting(monkeypatch)
    waiting = _upload(rig, RECEIPT + b"\xc3").json()["id"]
    assert _seen(rig, waiting) == ("reading", "👀", "working")


def test_a_business_that_does_not_read_receipts_is_check(rig) -> None:  # noqa: ANN001
    assert _reading(rig, False).status_code == 200
    saved = _upload(rig, RECEIPT + b"\xc4").json()["id"]
    assert _seen(rig, saved) == ("needs_attention", "✅", "done")
