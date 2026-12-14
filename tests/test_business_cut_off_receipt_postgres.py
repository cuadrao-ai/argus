"""Over HTTP, on the real app, Auth and Postgres: the top half of a long
receipt, cut off before its total, is an open record in Bandeja when its read
names the supplier RNC, the NCF or the e-NCF (#2884). No accept takes it while
the amount is missing, so it adds no money, no Inicio total and no 606 line. A
read that names only a merchant stays a refused file."""

from __future__ import annotations

import pytest

from tests import test_business_listos_postgres as listos
from tests import test_business_scope_switch_routes_postgres as scope
from tests.business.receipt_stub import receipt_date, receipt_month
from tests.business.test_business_api import RECEIPT
from tests.test_business_fiscal_routes_postgres import dgii_file
from tests.test_business_listos_postgres import (
    ECF,
    SUPPLIER,
    _approve_alone,
    _approve_many,
    _counts,
    _get,
    _group,
    _label,
    _money,
    _named,
    _results,
    _state,
)
from tests.test_business_reading_setting_postgres import _upload

pytestmark = [scope.pytestmark, pytest.mark.usefixtures("typed_notes_on")]
people = scope.web
rig = listos.rig


def _top_half(rig, named: dict) -> str:  # noqa: ANN001
    """One upload the stub reads as the top half of a long receipt: the read
    says it is cut off, names the supplier as ``named`` does, and has no
    total, no price and no purchase row. The receipt's id."""

    index = next(rig.reads)
    rig.stub.complete = False
    rig.stub.rows = []
    rig.stub.details = {
        "merchant": f"FERRETERIA {index}",
        "occurred_on": receipt_date(),
        **named,
    }
    uploaded = _upload(rig, RECEIPT + index.to_bytes(4, "big"))
    assert uploaded.status_code == 200, uploaded.text
    return uploaded.json()["id"]


@pytest.mark.parametrize(
    ("named", "record"),
    [
        pytest.param({"rnc": SUPPLIER}, True, id="an RNC"),
        pytest.param({"ncf": "B0100000095"}, True, id="an NCF"),
        pytest.param({"ecf": ECF}, True, id="an e-NCF"),
        pytest.param({}, False, id="a merchant only"),
    ],
)
def test_a_cut_off_receipt_with_no_total_is_a_record_when_it_names_its_supplier(
    rig,  # noqa: ANN001, F811
    named: dict,
    record: bool,
) -> None:
    receipt = _top_half(rig, named)

    assert _group(rig, receipt) == ("attention", "check_details")
    assert _label(rig, receipt) == "needs_attention"
    assert _counts(rig) == (0, 1)
    assert (_named(rig, receipt)["draft_id"] is not None) is record


def test_the_top_half_of_a_long_receipt_is_never_accepted_and_adds_no_money(rig) -> None:  # noqa: ANN001, F811
    receipt = _top_half(rig, {"rnc": SUPPLIER, "ncf": "B0100000094"})
    item = _named(rig, receipt)
    dossier = _get(rig, f"/business/drafts/{item['draft_id']}/dossier")
    facts = dossier["facts"]
    assert (facts["amount"]["state"], facts["fiscal"]["rnc"]["value"]) == (
        "unknown",
        SUPPLIER,
    )
    assert facts["fiscal"]["ncf"]["value"] == "B0100000094"
    assert "missing_amount" in dossier["listo_gaps"]
    assert dossier["approval_available"] is False

    assert [outcome for outcome, _ in _results(_approve_many(rig, [item]))] == ["refused"]
    alone = _approve_alone(rig, item)
    assert alone.status_code == 422, alone.text
    assert _state(item)[0] == "open"
    assert _money(rig) == 0
    first, last = receipt_month()
    month = {"from": first.isoformat(), "to": last.isoformat()}
    assert _get(rig, "/business/overview", **month)["totals"] == []
    assert dgii_file(rig, "purchase") == []
