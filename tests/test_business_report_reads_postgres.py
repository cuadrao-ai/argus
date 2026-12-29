"""Over HTTP, on the real app, Auth and Postgres: Registros, its files, the
export preview, the month close, the handover package and each record's
dossier answer exactly as when every approval sent its whole stored resolution,
the records and the drafts each read their linked sources and the month close
asked the DGII register once for each number: every field, the money to the
cent in its own currency, every 606 and 607 line in its order, and the same
file names and bytes. The month close sends the same statements however many
suppliers and clients its records name."""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime, timezone
from io import BytesIO
from zipfile import ZipFile

import psycopg
import pytest
from argus.domain.business import reporting_file

from tests import test_business_listos_postgres as listos
from tests import test_business_request_statements_postgres as statements
from tests import test_financial_accounts_postgres as shared
from tests.business_list_mix import (
    MONTH,
    SCALING_KINDS,
    _act,
    _dossier,
    _own,
    own_supplier,
    seed,
)
from tests.business_report_old_path import old_path
from tests.test_business_receipt_parts_postgres import _join
from tests.test_business_request_statements_postgres import send
from tests.test_business_scope_switch_routes_postgres import API, _as

pytestmark = [*statements.pytestmark, pytest.mark.usefixtures("receipt_parts_on")]
people = statements.people
listos_rig = statements.listos_rig
rig = statements.rig
#: The mixed seed, then a purchase marked Personal after it was accepted, so
#: its approved facts are no longer its draft's, a purchase whose supplier
#: only the register makes valid, and two sales, each to a client of its own.
KINDS = (
    *SCALING_KINDS,
    _own(("marked_later", lambda i, d: {}, ("approve", "personal"))),
    (
        "listed_bad_digit",
        lambda i, d: {"rnc": listos.LISTED_BAD_DIGIT},
        ("declare", "approve"),
    ),
    _own(("sale_listed", lambda i, d: {}, ("venta", "approve"))),
    _own(("sale_unlisted", lambda i, d: {}, ("venta", "approve"))),
)
#: How the DGII register lists the supplier or the client of a kind's
#: receipt. A kind with a number of its own that is not here is not on it.
LISTED = {
    "accepted": "ACTIVO",
    "accepted_discount": "SUSPENDIDO",
    "october": "SUSPENDIDO",
    "sale_listed": "ACTIVO",
}
#: The most rounds of ``KINDS`` a test seeds.
ROUNDS = 3
#: The one instant both paths export at: a file is named to the minute of the
#: transaction it reads in, and each path reads in its own.
EXPORTED_AT = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
#: The tabs of Registros, each by its name: what the page asks for.
TABS = {
    family: {"schema_version": 2, "filters": {"record_families": [family]}}
    for family in ("purchase", "sale")
}
REPORTS = {
    "all": {},
    **TABS,
    "USD by amount": {
        "schema_version": 2,
        "sort": "amount_asc",
        "filters": {"currencies": ["USD"]},
    },
}
MONTHS = ("2026-11", "2026-10")
TABLE = [
    "counterparty_id",
    "date",
    "net_amount",
    "itbis_amount",
    "gross_amount",
    "stage",
    "fiscal_number",
    "note",
]
#: Each file a tab exports, by its name.
FILES = {
    f"{family} {mode} {extension}": {
        "report": report,
        "mode": mode,
        "columns": columns,
        "format": extension,
    }
    for family, report in TABS.items()
    for mode, columns in (("dgii", []), ("table", TABLE))
    for extension in ("csv", "xlsx")
}


@pytest.fixture
def register() -> Iterator[None]:
    """The numbers ``LISTED`` names on the DGII register for one test, for
    every round of ``KINDS``, and off it after."""

    listed = {listos.LISTED_BAD_DIGIT: "ACTIVO"}
    for index in range(1, ROUNDS * len(KINDS) + 1):
        status = LISTED.get(KINDS[index % len(KINDS)][0])
        if status:
            listed[own_supplier(index)] = status
    with psycopg.connect(shared.DSN) as db:
        db.execute(
            "insert into public.dgii_rnc (rnc, name, trade_name, status, file_date)"
            " select rnc, 'FERRETERIA REGISTRADA', null, status, %s"
            " from unnest(%s::text[], %s::text[]) as listed(rnc, status)",
            (date(2026, 10, 17), list(listed), list(listed.values())),
        )
    yield
    with psycopg.connect(shared.DSN) as db:
        db.execute("delete from public.dgii_rnc where rnc=any(%s)", (list(listed),))


def _edited(rig, receipt_id: str, change) -> None:  # noqa: ANN001
    """One review of an accepted record: ``change`` gives its body from the
    dossier the owner has open."""

    dossier = _dossier(rig, rig.alice, receipt_id)
    listos._review(rig, dossier, change(dossier))


def _renamed(dossier: dict) -> dict:
    return {"facts": {"counterparty": {"state": "known", "value": "Colmado Prueba"}}}


def _sale_answered(dossier: dict) -> dict:
    """The 607 answers of an accepted sale paid in whole to the bank."""

    known = dossier["facts"]["fiscal"]
    return {
        "dgii": {
            "fiscal": {name: known[name]["value"] for name in ("rnc", "ncf", "itbis")},
            "declaration": {
                **dossier["dgii"],
                "income_type": "1",
                "bank": dossier["facts"]["amount"]["value"],
            },
        }
    }


def _joined(rig) -> str:  # noqa: ANN001
    """Two halves of one paper joined as one record and accepted; the receipt
    the record keeps."""

    halves = []
    for byte, missing in ((1, "rnc"), (2, "ncf")):
        listos._set_read(rig, 9_021, {missing: None})
        uploaded = listos._upload(rig, listos.RECEIPT + bytes([byte]))
        assert uploaded.status_code == 200, uploaded.text
        halves.append(uploaded.json()["id"])
    kept, other = (listos._named_draft(rig, half) for half in halves)
    listos._set_read(rig, 9_077, {})
    joined = _join(rig, [other, kept])
    assert joined.status_code == 200, joined.text
    _act(rig, rig.alice, halves[0], "approve")
    return halves[0]


def records(rig) -> dict[str, str]:  # noqa: ANN001
    """One round of ``KINDS``, the October purchase renamed after it was
    accepted, the listed client's sale with its 607 answers, and a joined
    record; each receipt id with its kind."""

    kinds = seed(rig, rig.alice, len(KINDS), workers=3, kinds=KINDS)
    by_kind = {kind: receipt for receipt, kind in kinds.items()}
    _edited(rig, by_kind["october"], _renamed)
    _edited(rig, by_kind["sale_listed"], _sale_answered)
    return {**kinds, _joined(rig): "joined"}


def reads(rig, kinds: dict[str, str]) -> list[tuple[str, str, str, dict]]:  # noqa: ANN001
    """Every read compared: its name, method, path and request arguments. A
    receipt with no draft has no dossier."""

    found = [
        *(
            (f"Registros {name}", "POST", "/business/reports/query", {"json": report})
            for name, report in REPORTS.items()
        ),
        *(
            (f"month close {month}", "GET", "/business/month-close", {"params": {"month": month}})
            for month in MONTHS
        ),
        *(
            (f"preview {family}", "POST", "/business/reports/export/preview", {"json": {"report": tab}})
            for family, tab in TABS.items()
        ),
        *(
            (f"file {name}", "POST", "/business/reports/export", {"json": choice})
            for name, choice in FILES.items()
        ),
        (
            "handover package",
            "GET",
            "/business/exports",
            {"params": {"start": MONTH["from"], "end": MONTH["to"]}},
        ),
    ]
    for receipt, kind in kinds.items():
        detail = rig.client.get(f"{API}/business/receipts/{receipt}", headers=rig.alice.headers)
        draft = detail.json().get("draft_id")
        if draft:
            found.append((f"dossier {kind}", "GET", f"/business/drafts/{draft}/dossier", {}))
    return found


def package(content: bytes) -> dict:
    """A handover package's files by name, without what holds the instant it
    was built at: the spreadsheet, and in the manifest that instant and the
    spreadsheet's digest."""

    with ZipFile(BytesIO(content)) as zipped:
        files = {name: zipped.read(name) for name in zipped.namelist()}
    del files["records.xlsx"]
    manifest = json.loads(files["manifest.json"])
    del manifest["captured_at"], manifest["files"]["records.xlsx"]
    return {**files, "manifest.json": manifest}


def answers(rig, asked: list, headers: dict) -> dict[str, tuple]:  # noqa: ANN001
    """What each read answers, by its name: the status, and of an answer the
    list version and the body, a file with its name and bytes, without the
    instant Registros was read at."""

    found = {}
    for name, method, path, kwargs in asked:
        answer = rig.client.request(method, f"{API}{path}", headers=headers, **kwargs)
        if answer.status_code != 200:
            found[name] = (answer.status_code,)
        elif path == "/business/exports":
            found[name] = (200, package(answer.content))
        elif path.endswith("/export"):
            found[name] = (200, answer.headers["content-disposition"], answer.content)
        else:
            body = {key: value for key, value in answer.json().items() if key != "captured_at"}
            found[name] = (200, answer.headers.get("etag"), body)
    return found


@pytest.fixture
def one_export_instant(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every export and preview reads at ``EXPORTED_AT``."""

    read_export_source = reporting_file.read_export_source
    monkeypatch.setattr(
        reporting_file,
        "read_export_source",
        lambda *args, **kwargs: replace(
            read_export_source(*args, **kwargs), observed_at=EXPORTED_AT
        ),
    )


def month_close_statements(rig) -> int:  # noqa: ANN001
    sent = send(
        rig,
        "GET",
        "/business/month-close",
        params={"month": MONTHS[0]},
        headers=rig.alice.headers,
    )
    assert sent.status == 200, sent.body
    return sent.statements


def test_the_report_reads_answer_as_the_reads_they_replaced(
    rig,  # noqa: ANN001
    register: None,
    one_export_instant: None,
) -> None:
    asked = reads(rig, records(rig))
    for viewer, headers in (("owner", rig.alice.headers), ("member", _as(rig.bob, rig.grant_a))):
        now = answers(rig, asked, headers)
        with old_path():
            before = answers(rig, asked, headers)
        for name, answer in now.items():
            assert answer == before[name], (viewer, name)

    owner = answers(rig, asked, rig.alice.headers)
    refused = {name for name, answer in owner.items() if answer[0] != 200}
    # Only a deleted receipt's record may be gone.
    assert refused <= {"dossier deleted", "dossier accepted_deleted"}, refused
    assert {"dossier joined", "dossier marked_later", "dossier october"} <= set(owner)
    _, _, registros = owner["Registros all"]
    # Each currency has totals of its own.
    assert {"DOP", "USD"} <= {total["currency"] for total in registros["totals"]}
    for family in TABS:
        _, _, content = owner[f"file {family} dgii csv"]
        # Under its header, each DGII file holds the records a person completed.
        assert len(content.decode("utf-8-sig").splitlines()) > 1, family


def test_the_month_close_sends_the_same_statements_for_more_suppliers_and_clients(
    rig,  # noqa: ANN001
    register: None,
) -> None:
    seed(rig, rig.alice, len(KINDS), workers=3, kinds=KINDS)
    fewer = month_close_statements(rig)
    seed(
        rig,
        rig.alice,
        (ROUNDS - 1) * len(KINDS),
        first=len(KINDS) + 1,
        workers=3,
        kinds=KINDS,
    )
    assert month_close_statements(rig) == fewer
    with old_path():
        assert month_close_statements(rig) > fewer
