"""Open drafts left Registros and a downloaded line keeps its current stage, so
`awaiting_approval` and `exported` are no stages. A saved view or an old tab
that still names one keeps the stages that remain."""

import pytest
from argus.domain.business.reporting_preferences import ReportInput
from argus.domain.business.reporting_query import ReportFilters, ReportRequest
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
