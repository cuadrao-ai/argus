"""Over HTTP, on the real app, Auth and Postgres, under production's switches:
the export preview sends the same statements whether the month holds one
round of 606 lines or three, within its ceiling, answers with the counts,
notices and lines it had before its statements were cut, and writes nothing."""

from __future__ import annotations

import json
import os
from pathlib import Path

import psycopg
import pytest

from tests import test_business_request_statements_postgres as statements
from tests import test_financial_accounts_postgres as shared
from tests.business_list_mix import SCALING_KINDS, own_supplier, seed, undated
from tests.business_production_switches import (  # noqa: F401
    production_env,
    production_rig,
)
from tests.business_statement_scaling import PURCHASES
from tests.test_business_request_statements_postgres import send
from tests.test_business_scope_switch_routes_postgres import API

pytestmark = statements.pytestmark
people = statements.people
listos_rig = statements.listos_rig
rig = statements.rig

PREVIEW = "/business/reports/export/preview"
#: The most statements the preview may send, however many lines and suppliers
#: the month holds. Before it read each fact once: 70 on one round of
#: ``SCALING_KINDS`` and 80 on three, one more for each supplier. Before its
#: snapshot proved the grant once: 60. Before the Bandeja count read only what
#: it counts: 52.
CEILING = 41
#: What the preview and the 606 file answered before the statements were cut,
#: on one round of ``SCALING_KINDS`` and on three. Rewrite them only for a
#: change of answer that is meant: ``CUADRAO_CAPTURE_EXPORT_PREVIEW_FACTS=1``
#: writes what the routes answer now.
FACTS = Path(__file__).parent / "business" / "fixtures" / "export_preview_facts.json"
_FINGERPRINT = """
select table_name, (xpath('/row/mark/text()', query_to_xml(format(
    'select count(*) || '':'' || coalesce(max(xmin::text::bigint), 0) as mark from public.%I',
    table_name), false, true, '')))[1]::text
from information_schema.tables
where table_schema = 'public' and table_type = 'BASE TABLE'
order by table_name
"""


#: How the DGII register lists the supplier of each receipt, by the receipt's
#: position in thirds. The last third is not on the register.
LISTED = ("ACTIVO", "SUSPENDIDO")


@pytest.fixture
def register():  # noqa: ANN201
    """The suppliers of three rounds of receipts on the DGII register for one
    test, and off it after."""

    listed = {
        own_supplier(index): LISTED[index % 3]
        for index in range(1, 3 * len(SCALING_KINDS) + 1)
        if index % 3 < len(LISTED)
    }
    with psycopg.connect(shared.DSN) as db:
        db.execute(
            "insert into public.dgii_rnc (rnc, name, trade_name, status, file_date)"
            " select rnc, 'FERRETERIA REGISTRADA', null, status, '2026-10-17'"
            " from unnest(%s::text[], %s::text[]) as listed(rnc, status)",
            (list(listed), list(listed.values())),
        )
    yield
    with psycopg.connect(shared.DSN) as db:
        db.execute("delete from public.dgii_rnc where rnc=any(%s)", (list(listed),))


def preview_facts(body: dict) -> dict:
    """The preview's answer without its file names, which hold the minute it
    was read at and the name of a Business made for this run."""

    return {
        "bandeja_count": body["bandeja_count"],
        "table": {
            name: selection
            and {key: value for key, value in selection.items() if key != "filenames"}
            for name, selection in body["table"].items()
        },
        "dgii": {key: value for key, value in body["dgii"].items() if key != "filenames"},
    }


def lines_606(rig) -> list[str]:  # noqa: ANN001
    """The month's 606 file, its lines in one order: two purchases of one day
    come in the order of ids made for this run."""

    answer = rig.client.post(
        f"{API}/business/reports/export",
        json={"report": PURCHASES, "mode": "dgii", "format": "csv"},
        headers=rig.alice.headers,
    )
    assert answer.status_code == 200, answer.text
    header, *lines = answer.content.decode("utf-8-sig").splitlines()
    return [header, *sorted(lines)]


def rows_and_newest_change() -> dict[str, str]:
    """Each table's row count and the newest insert or update it holds."""

    with psycopg.connect(shared.DSN) as db:
        return dict(db.execute(_FINGERPRINT).fetchall())


def test_the_preview_sends_the_same_statements_however_many_lines(production_rig, register) -> None:  # noqa: ANN001, F811
    rig = production_rig
    kinds: dict[str, str] = {}
    sent: dict[str, int] = {}
    found: dict[str, dict] = {}
    for rounds in (1, 3):
        kinds.update(
            seed(
                rig,
                rig.alice,
                rounds * len(SCALING_KINDS) - len(kinds),
                first=len(kinds) + 1,
                workers=3,
                kinds=SCALING_KINDS,
            )
        )
        preview = send(rig, "POST", PREVIEW, json={"report": PURCHASES}, headers=rig.alice.headers)
        assert preview.status == 200, preview.body
        sent[str(rounds)] = preview.statements
        found[str(rounds)] = {"preview": preview_facts(preview.body), "lines_606": lines_606(rig)}
    found = json.loads(undated(json.dumps(found)))
    if os.getenv("CUADRAO_CAPTURE_EXPORT_PREVIEW_FACTS"):
        FACTS.write_text(json.dumps(found, indent=1, sort_keys=True) + "\n")
    assert found == json.loads(FACTS.read_text())
    assert sent["3"] == sent["1"] <= CEILING, sent


def test_the_preview_writes_nothing(production_rig) -> None:  # noqa: ANN001, F811
    rig = production_rig
    seed(rig, rig.alice, 5, workers=3, kinds=SCALING_KINDS)
    before = rows_and_newest_change()
    preview = send(rig, "POST", PREVIEW, json={"report": PURCHASES}, headers=rig.alice.headers)
    assert preview.status == 200, preview.body
    assert preview.body["dgii"]["record_count"] > 0
    assert rows_and_newest_change() == before
