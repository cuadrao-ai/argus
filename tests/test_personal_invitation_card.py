"""The invite card after a clean 606 or 607: the export's offer and the two writes."""

from __future__ import annotations

from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from argus.api import business_reports, state
from argus.api.business import require_business_person, require_business_surface
from argus.api.business_drafts import require_drafts
from argus.api.main import app
from argus.api.routers import personal_invitations
from argus.api.schemas import User
from argus.domain.business.authority import ActionError
from argus.domain.business.reporting_file import (
    RecordsExport,
    RecordsFile,
    build_file,
    summarize_export,
)
from argus.domain.personal_invitation_card import (
    export_month,
    showing_cutoff,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg import OperationalError

from tests.business.test_records_file import books, report

HEADER = "X-Invite-Card"
CARD = "/api/v1/personal-invitations/card"
EXPORT = {
    "report": {
        "schema_version": 2,
        "filters": {"record_families": ["purchase"], "currencies": ["DOP"]},
    },
    "mode": "dgii",
    "format": "csv",
}


class Cards:
    """Stands in for the table: answers ``due`` and keeps what it was asked."""

    def __init__(self, due: bool = True, fails: bool = False) -> None:
        self.due, self.fails, self.asked = due, fails, []

    def _ask(self, name: str, person_id: object, now: datetime) -> None:
        assert now.tzinfo is not None
        self.asked.append((name, str(person_id)))
        if self.fails:
            raise OperationalError("the database is away")

    def offer(self, person_id: object, now: datetime) -> bool:
        self._ask("offer", person_id, now)
        return self.due

    def shown(self, person_id: object, now: datetime) -> None:
        self._ask("shown", person_id, now)

    def closed(self, person_id: object, now: datetime) -> None:
        self._ask("closed", person_id, now)


@pytest.fixture
def invitations_on(monkeypatch):
    monkeypatch.setenv("CUADRAO_PERSONAL_INVITATIONS_ENABLED", "true")
    monkeypatch.setenv("CUADRAO_PUBLIC_ACCOUNT_ACCESS_ENABLED", "false")
    monkeypatch.setattr(state, "DATABASE_URL", "postgresql://example.test/cards")


@pytest.fixture
def cards(monkeypatch):
    def use(**answers) -> Cards:
        table = Cards(**answers)
        monkeypatch.setattr(personal_invitations, "_cards", lambda: table)
        return table

    return use


@pytest.fixture
def export(monkeypatch):
    """Exports ``file`` as one person, with no database behind the route."""

    person = uuid4()
    actor = SimpleNamespace(
        actor=SimpleNamespace(space_id=uuid4(), actor_id=person), space_name=None
    )
    reports = FastAPI()

    @reports.middleware("http")
    async def request_id(request, call_next):
        request.state.request_id = "synthetic-export"
        return await call_next(request)

    reports.include_router(business_reports.router)
    reports.dependency_overrides[require_business_surface] = lambda: None
    reports.dependency_overrides[require_drafts] = lambda: SimpleNamespace(
        service=SimpleNamespace(authority=None), for_space=lambda request, spaces: actor
    )
    reports.dependency_overrides[require_business_person] = lambda: SimpleNamespace(
        person_id=str(person), spaces=SimpleNamespace()
    )
    monkeypatch.setattr(
        business_reports.business_analytics, "records_exported", lambda **facts: None
    )

    def run(file: RecordsFile | Exception):
        def export_file(*args, **kwargs) -> RecordsFile:
            if isinstance(file, Exception):
                raise file
            return file

        monkeypatch.setattr(business_reports, "export_file", export_file)
        return TestClient(reports).post("/reports/export", json=EXPORT)

    return SimpleNamespace(run=run, person=str(person))


def _file(**facts) -> RecordsFile:
    return RecordsFile("606.csv", "text/csv", b"a,b\n1,2\n", **{"row_count": 7, **facts})


@pytest.mark.parametrize("form", ["606", "607"])
def test_a_clean_file_carries_the_card_the_table_says_is_due(
    invitations_on, cards, export, form
):
    table = cards(due=True)

    answer = export.run(_file(form=form))

    assert (answer.status_code, answer.content) == (200, b"a,b\n1,2\n")
    assert answer.headers[HEADER] == form
    assert table.asked == [("offer", export.person)]


def test_a_clean_file_carries_no_card_when_none_is_due(invitations_on, cards, export):
    table = cards(due=False)

    answer = export.run(_file(form="606"))

    assert answer.status_code == 200
    assert HEADER not in answer.headers
    assert table.asked == [("offer", export.person)]


@pytest.mark.parametrize(
    "file",
    [
        pytest.param(_file(form="606", pending_count=1), id="pending records"),
        pytest.param(_file(), id="table mode"),
        pytest.param(_file(form="607", row_count=0), id="no lines"),
    ],
)
def test_any_other_file_asks_nothing_and_carries_no_card(
    invitations_on, cards, export, file
):
    table = cards(due=True)

    answer = export.run(file)

    assert (answer.status_code, answer.content) == (200, b"a,b\n1,2\n")
    assert HEADER not in answer.headers
    assert table.asked == []


def test_a_failed_build_asks_nothing(invitations_on, cards, export):
    table = cards(due=True)

    answer = export.run(ActionError("invalid_input", "business_export_family_required"))

    assert answer.status_code >= 400
    assert HEADER not in answer.headers
    assert table.asked == []


@pytest.mark.parametrize(
    "switch,public,database",
    [
        pytest.param("false", "false", "postgresql://example.test/cards", id="off"),
        pytest.param("true", "true", "postgresql://example.test/cards", id="public"),
        pytest.param("true", "false", None, id="no database"),
    ],
)
def test_invitations_off_add_no_work_to_the_export(
    monkeypatch, cards, export, switch, public, database
):
    monkeypatch.setenv("CUADRAO_PERSONAL_INVITATIONS_ENABLED", switch)
    monkeypatch.setenv("CUADRAO_PUBLIC_ACCOUNT_ACCESS_ENABLED", public)
    monkeypatch.setattr(state, "DATABASE_URL", database)
    table = cards(due=True)

    answer = export.run(_file(form="606"))

    assert (answer.status_code, answer.content) == (200, b"a,b\n1,2\n")
    assert HEADER not in answer.headers
    assert table.asked == []


def test_a_database_failure_still_delivers_the_file(invitations_on, cards, export):
    table = cards(fails=True)

    answer = export.run(_file(form="606"))

    assert (answer.status_code, answer.content) == (200, b"a,b\n1,2\n")
    assert answer.headers["content-disposition"].startswith("attachment")
    assert HEADER not in answer.headers
    assert table.asked == [("offer", export.person)]


def test_the_browser_may_read_the_card_header():
    answer = TestClient(app).get(
        "/api/v1/personal-invitations/available",
        headers={"Origin": "http://localhost:3000"},
    )

    assert HEADER in answer.headers["access-control-expose-headers"].split(", ")


def test_the_file_states_its_form_and_what_it_held_back(faker):
    source = books()
    preview = summarize_export(source, report()).dgii
    assert preview is not None and preview.pending_count > 0

    held = build_file(source, RecordsExport(report=report(), mode="dgii", format="csv"))
    table = build_file(
        source, RecordsExport(report=report(), mode="table", columns=("counterparty",))
    )

    assert (held.form, held.pending_count) == (preview.form, preview.pending_count)
    assert (table.form, table.pending_count) == (None, 0)


@pytest.mark.parametrize(
    "now,month",
    [
        ("2027-02-01T03:59:59+00:00", date(2027, 1, 1)),
        ("2027-02-01T04:00:00+00:00", date(2027, 2, 1)),
        ("2027-01-01T03:59:59+00:00", date(2026, 12, 1)),
        ("2027-06-15T12:00:00-04:00", date(2027, 6, 1)),
    ],
)
def test_a_month_starts_at_midnight_in_santo_domingo(now, month):
    assert export_month(datetime.fromisoformat(now)) == month


@pytest.mark.parametrize(
    "now,cutoff",
    [
        ("2027-06-15T12:00:00-04:00", "2027-03-15T12:00:00-04:00"),
        ("2027-02-10T03:00:00+00:00", "2026-11-09T23:00:00-04:00"),
        # No 31 November or 30 February: the last day of that month stands in.
        ("2027-05-31T08:00:00-04:00", "2027-02-28T08:00:00-04:00"),
        ("2028-05-30T08:00:00-04:00", "2028-02-29T08:00:00-04:00"),
    ],
)
def test_another_showing_waits_three_calendar_months(now, cutoff):
    answer = showing_cutoff(datetime.fromisoformat(now))

    assert answer == datetime.fromisoformat(cutoff)


@pytest.mark.parametrize("write", ["shown", "closed"])
@pytest.mark.parametrize("switch,public", [("false", "false"), ("true", "true")])
def test_the_card_writes_are_gone_with_invitations_off(
    monkeypatch, signed_in, cards, write, switch, public
):
    monkeypatch.setenv("CUADRAO_PERSONAL_INVITATIONS_ENABLED", switch)
    monkeypatch.setenv("CUADRAO_PUBLIC_ACCOUNT_ACCESS_ENABLED", public)
    table = cards()

    answer = TestClient(app).post(f"{CARD}/{write}")

    assert answer.status_code == 404
    assert (signed_in.calls, table.asked) == (0, [])


@pytest.mark.parametrize("write", ["shown", "closed"])
def test_a_card_write_records_the_signed_in_person(
    monkeypatch, invitations_on, signed_in, cards, write
):
    monkeypatch.delenv("NEXT_PUBLIC_MOCK_AUTH", raising=False)
    monkeypatch.delenv("CUADRAO_MOCK_AUTH", raising=False)
    moment = datetime.now(timezone.utc)
    gateway = MagicMock()
    gateway.get_or_create_profile_for_auth_user = lambda identity: User(
        id=identity["id"], email=identity["email"], created_at=moment, updated_at=moment
    )
    monkeypatch.setattr(state, "supabase_gateway", gateway)
    person = str(uuid4())
    signed_in.add("person", user_id=person, email="person@example.test")
    table = cards()
    client = TestClient(app)

    assert client.post(f"{CARD}/{write}").status_code == 401
    assert table.asked == []

    refused = client.post(
        f"{CARD}/{write}",
        headers={"Authorization": "Bearer person", "Origin": "https://elsewhere.example"},
    )
    assert (refused.status_code, table.asked) == (403, [])

    answer = client.post(f"{CARD}/{write}", headers={"Authorization": "Bearer person"})

    assert (answer.status_code, answer.content) == (204, b"")
    assert answer.headers["cache-control"] == "no-store"
    assert table.asked == [(write, person)]
