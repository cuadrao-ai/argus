"""Open drafts left Registros and a downloaded line keeps its current stage, so
`awaiting_approval` and `exported` are no stages. A saved view or an old tab
that still names one keeps the stages that remain."""

from unittest.mock import MagicMock

import pytest
from argus.domain.business.reporting_preferences import ReportInput, ReportRequestV2
from argus.domain.business.reporting_query import ReportFilters, ReportRequest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import TypeAdapter, ValidationError


@pytest.mark.parametrize(
    ("sent", "kept"),
    [
        (["awaiting_approval"], ()),
        (["awaiting_approval", "exported"], ()),
        (["exported", "ready_for_export"], ("ready_for_export",)),
        (
            ["needs_fiscal_data", "awaiting_approval", "ready_for_export"],
            ("needs_fiscal_data", "ready_for_export"),
        ),
        (["needs_review"], ("needs_review",)),
    ],
)
def test_retired_stages_are_dropped_from_filters_and_request_bodies(sent, kept):
    assert ReportFilters(review_stages=sent).review_stages == kept
    request = ReportRequest(filters={"review_stages": sent})
    assert request.filters.review_stages == kept


def test_an_unknown_stage_is_still_refused():
    with pytest.raises(ValidationError):
        ReportFilters(review_stages=["awaiting_approval", "not_a_stage"])


@pytest.mark.parametrize("element", [{}, {"stage": "exported"}, [], ["exported"], 7, None])
@pytest.mark.parametrize("schema_version", [1, 2])
def test_a_stage_that_is_no_text_is_refused_beside_a_retired_one(
    element, schema_version
):
    body = {
        "schema_version": schema_version,
        "filters": {"review_stages": ["exported", element]},
    }
    with pytest.raises(ValidationError):
        TypeAdapter(ReportInput).validate_python(body)


@pytest.mark.parametrize(
    ("body", "read_as"),
    [
        ({}, ReportRequest),
        ({"filters": {"q": "pena"}, "page": 2}, ReportRequest),
        ({"schema_version": 1}, ReportRequest),
        ({"schema_version": 2, "sort": "amount_desc"}, ReportRequestV2),
    ],
)
def test_the_report_route_reads_a_body_without_a_version_as_version_one(
    monkeypatch, body, read_as
):
    from argus.api import business_reports
    from argus.api.business import require_business_person, require_business_surface
    from argus.api.main import app

    received = []

    def read_report(_authority, _actor, request):  # noqa: ANN001, ANN202
        received.append(request)
        raise HTTPException(418)

    monkeypatch.setattr(business_reports, "read_report", read_report)
    for dependency in (
        business_reports.require_drafts,
        require_business_person,
        require_business_surface,
    ):
        monkeypatch.setitem(app.dependency_overrides, dependency, lambda: MagicMock())
    answer = TestClient(app).post("/api/v1/business/reports/query", json=body)
    assert answer.status_code == 418, answer.text
    assert received == [read_as.model_validate(body)]
