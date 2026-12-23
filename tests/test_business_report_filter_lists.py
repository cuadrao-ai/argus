"""The filters that pick from a closed set hold each choice once, in a report,
in a file and in a saved view."""

from datetime import datetime, timezone
from typing import get_args
from uuid import uuid4

import pytest
from argus.api.main import app
from argus.domain.business.contracts.dgii import ExpenseType
from argus.domain.business.reporting_columns import Family
from argus.domain.business.reporting_file import RecordsExport
from argus.domain.business.reporting_preferences import ReportInput, Stage
from argus.domain.business.reporting_views import CreateView, SavedView, UpdateView
from pydantic import TypeAdapter, ValidationError

CHOICES = {
    "record_families": get_args(Family),
    "review_stages": get_args(Stage),
    "expense_types": (*get_args(ExpenseType), "missing"),
}


def _report(recipe):
    return TypeAdapter(ReportInput).validate_python(recipe).filters


def _file(recipe):
    return RecordsExport(report=recipe, mode="dgii").report.filters


def _created(recipe):
    return CreateView(name="Vista", recipe=recipe).recipe.filters


def _updated(recipe):
    return UpdateView(name="Vista", recipe=recipe, expected_version=1).recipe.filters


def _stored(recipe):
    now = datetime.now(timezone.utc)
    row = {"id": uuid4(), "name": "Vista", "recipe": recipe, "version": 1}
    return SavedView.model_validate(
        {**row, "created_at": now, "updated_at": now}
    ).recipe.filters


every_reader = pytest.mark.parametrize(
    "read", [_report, _file, _created, _updated, _stored]
)
every_version = pytest.mark.parametrize("version", [1, 2])
every_list = pytest.mark.parametrize("field", CHOICES)


@every_reader
@every_version
@every_list
def test_a_repeated_choice_counts_once_in_the_order_it_came(read, version, field):
    choices = CHOICES[field][::-1]
    recipe = {"schema_version": version, "filters": {field: [*choices, *choices] * 300}}
    assert getattr(read(recipe), field) == choices


@every_reader
@every_version
@every_list
def test_an_empty_list_filters_nothing(read, version, field):
    for filters in ({field: []}, {}):
        kept = read({"schema_version": version, "filters": filters})
        assert getattr(kept, field) == ()


@every_reader
@every_version
@every_list
@pytest.mark.parametrize("unknown", ["otro", 7, None, {}, ["sale"]])
def test_an_unknown_choice_is_refused_beside_a_known_one(read, version, field, unknown):
    known = CHOICES[field][0]
    with pytest.raises(ValidationError):
        read({"schema_version": version, "filters": {field: [known, unknown]}})


@every_reader
@every_version
@every_list
def test_a_long_list_of_unknown_choices_gets_a_short_refusal(read, version, field):
    unknown = [f"otro-{number}" for number in range(5000)]
    with pytest.raises(ValidationError) as refused:
        read({"schema_version": version, "filters": {field: unknown}})
    assert refused.value.error_count() < 50


def test_a_stored_stage_list_drops_retired_stages_before_it_counts():
    stored = ["exported", "awaiting_approval", *CHOICES["review_stages"]] * 300
    assert (
        _stored({"filters": {"review_stages": stored}}).review_stages
        == (CHOICES["review_stages"])
    )


def test_the_published_filters_name_a_limit_for_every_list():
    schemas = app.openapi()["components"]["schemas"]
    for name in ("ReportFilters", "ReportFiltersV2", "ViewFilters", "ViewFiltersV2"):
        lists = {
            field: schema["maxItems"]
            for field, schema in schemas[name]["properties"].items()
            if schema.get("type") == "array"
        }
        assert {field: lists[field] for field in CHOICES} == {
            field: len(choices) for field, choices in CHOICES.items()
        }
