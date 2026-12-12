"""A run opens only when the analytics provider accepts the deletion
credentials. A refusal found after the data is gone would leave the account
locked with nothing to finish the run (#2832)."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

import httpx
import psycopg
import pytest
from argus.api.routers import account as account_route
from argus.domain.account_deletion.service import AccountDeletionIncomplete
from argus.observability.posthog_deletion import PostHogEventDeletion

from tests.household.financial_fixtures import DSN
from tests.household.financial_fixtures import lane as lane  # noqa: F401 - fixture
from tests.test_account_deletion_api_postgres import (  # noqa: F401 - fixtures
    URL,
    _bearer,
    _session,
    _token,
    route,
)
from tests.test_account_deletion_fk_census_postgres import (
    _invite_code_secret,  # noqa: F401 - autouse fixture
)
from tests.test_account_deletion_postgres import (  # noqa: F401 - fixtures
    SqlAuthAdmin,
    _age,
    _locked,
    _run,
    _run_id,
    _service,
    world,
)

pytestmark = pytest.mark.skipif(not DSN, reason="Disposable PostgreSQL required")

PREVIEW = "/api/projects/1/data_deletion_requests/preview/"
SUBMIT = "/api/projects/1/data_deletion_requests/"


class Provider:
    """The analytics provider, answering by request kind and keeping each call."""

    def __init__(self, *, access, submit=None, poll=None):  # noqa: ANN001
        self.calls: list[tuple[str, str]] = []
        self.answers = {"access": access, "submit": submit, "poll": poll}
        self.request_id = str(uuid4())

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        kind = (
            "access"
            if path == PREVIEW
            else "submit"
            if request.method == "POST"
            else "poll"
        )
        self.calls.append((kind, path))
        answer = self.answers[kind]
        if answer == "timeout":
            raise httpx.ReadTimeout("synthetic", request=request)
        if isinstance(answer, int):
            return httpx.Response(answer, json={"detail": "synthetic"})
        return httpx.Response(200 if kind != "submit" else 201, json=answer(request))

    def kinds(self) -> list[str]:
        return [kind for kind, _ in self.calls]

    def adapter(self) -> PostHogEventDeletion:
        return PostHogEventDeletion(
            "https://analytics.example.test",
            "1",
            "synthetic",
            transport=httpx.MockTransport(self),
        )


def _count(_request: httpx.Request) -> dict:
    return {"count": 0}


def _post(lane, world, route, provider, admin):  # noqa: ANN001, ANN202, F811
    a = world["a"]
    session = _session(a)
    route["sessions"].append(session)
    service = _service(lane, admin, analytics=provider.adapter(), allow_fake=False)
    try:
        with patch.object(
            account_route, "account_deletion_service", return_value=service
        ):
            return route["client"].post(
                URL, json={"confirm": True}, headers=_bearer(_token(a, session))
            )
    finally:
        world["placeholders"] += admin.created


def _account_rows(world) -> int:  # noqa: ANN001, F811
    with psycopg.connect(DSN) as c:
        return c.execute(
            "select count(*) from public.financial_accounts where user_id = %s",
            (world["a"],),
        ).fetchone()[0]


@pytest.mark.parametrize("answer", [401, 403, 404, 429, 500, "timeout"])
def test_access_not_acceptedanswers_503_and_leaves_the_account_untouched(
    lane,  # noqa: F811
    world,  # noqa: F811
    route,  # noqa: F811
    answer,
) -> None:
    a = world["a"]
    rows = _account_rows(world)
    assert rows > 0
    provider, admin = Provider(access=answer), SqlAuthAdmin()

    response = _post(lane, world, route, provider, admin)

    assert response.status_code == 503, response.text
    assert response.json()["code"] == "account_deletion_unavailable"
    assert provider.kinds() == ["access"]
    assert admin.locked == admin.created == admin.deleted == []
    assert _locked(a) == (False, False)
    assert _account_rows(world) == rows
    assert _service(lane, SqlAuthAdmin()).deletion_eligibility(a).blockers == []


def test_accepted_access_opens_the_run_and_submits_as_before(
    lane,  # noqa: F811
    world,  # noqa: F811
    route,  # noqa: F811
) -> None:
    a = world["a"]
    provider = Provider(access=_count, submit=403)
    admin = SqlAuthAdmin()

    response = _post(lane, world, route, provider, admin)

    assert response.status_code == 202, response.text
    assert response.json() == {"status": "in_progress", "pending": ["analytics"]}
    assert provider.kinds()[0] == "access" and "submit" in provider.kinds()
    assert provider.kinds().count("access") == 1
    assert _locked(a) == (True, True)
    assert _run(_run_id(a))[4]["analytics"] == "operator_needed"
    assert _service(lane, SqlAuthAdmin()).delete_account(user_id=a).status == "done"


@pytest.mark.parametrize("door", ["retry", "sweep"])
@pytest.mark.parametrize("access_now", [403, 500, "timeout"])
def test_a_started_run_finishes_without_asking_for_access_again(
    lane,  # noqa: F811
    world,  # noqa: F811
    door,
    access_now,
) -> None:
    a, admin = world["a"], SqlAuthAdmin()
    opened = Provider(access=_count, submit=None)
    opened.answers["submit"] = lambda request: {
        "id": opened.request_id,
        "submission_id": _run_id(a),
        "status": "pending",
    }
    with pytest.raises(AccountDeletionIncomplete):
        _service(
            lane, admin, analytics=opened.adapter(), allow_fake=False
        ).delete_account(user_id=a)
    world["placeholders"] += admin.created
    run_id = _run_id(a)
    assert _locked(a) == (True, True)

    later = Provider(
        access=access_now,
        poll=lambda _: {
            "id": opened.request_id,
            "submission_id": run_id,
            "status": "completed",
        },
    )
    service = _service(lane, admin, analytics=later.adapter(), allow_fake=False)
    if door == "retry":
        assert service.delete_account(user_id=a).status == "done"
    else:
        _age(a, timedelta(days=8), step="analytics")
        assert service.resume_pending()["done"] >= 1

    assert later.kinds() == ["poll"]
    assert admin.deleted == [a]
    assert _run(run_id)[0] == "done"
