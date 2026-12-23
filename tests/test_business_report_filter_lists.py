"""Every list and text of a report recipe has a limit, in a report, in a file and
in a saved view. A filter that picks from a closed set holds each choice once."""

from datetime import datetime, timezone
from typing import get_args
from uuid import uuid4

import pytest
from argus.api.main import app
from argus.domain.business.contracts.dgii import ExpenseType
from argus.domain.business.reporting_columns import TABLE_COLUMNS, Family
from argus.domain.business.reporting_file import RecordsExport
from argus.domain.business.reporting_preferences import ReportInput, Stage
from argus.domain.business.reporting_views import (
    CreateView,
    SavedView,
    UpdateView,
    ViewRecipeInput,
)
from pydantic import TypeAdapter, ValidationError

CHOICES = {
    "record_families": get_args(Family),
    "review_stages": get_args(Stage),
    "expense_types": (*get_args(ExpenseType), "missing"),
}

OLD_COLUMNS = [
    *("missing", "funding", "family", "currency", "missing", "currency"),
    *(key for key in TABLE_COLUMNS if key not in ("payment_form", "net_amount")),
]
#: Recipes the schema took before its lists and amounts had these limits.
STORED_BEFORE = {
    "amounts": {
        "schema_version": 1,
        "filters": {
            "currencies": ["DOP"],
            "amount_min": "0" * 40 + "1",
            "amount_max": " " * 60 + "0" * 4000 + "900000.50",
        },
    },
    "amounts in version two": {
        "schema_version": 2,
        "filters": {"currencies": ["DOP"], "amount_min": "0" * 60 + "1.50"},
    },
    "repeated choices": {
        "schema_version": 2,
        "filters": {
            "record_families": ["purchase"] * 500,
            "review_stages": ["exported", *CHOICES["review_stages"]] * 500,
            "expense_types": ["missing", "02"] * 500,
        },
    },
    "old columns": {
        "schema_version": 2,
        "presentation": {
            "order": OLD_COLUMNS,
            "hidden": ["currency", "family", "missing", "attachment"],
        },
    },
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


@every_reader
@pytest.mark.parametrize("field", ["currencies", "counterparties", "categories"])
def test_a_long_list_of_wrong_values_gets_a_short_refusal(read, field):
    with pytest.raises(ValidationError) as refused:
        read({"schema_version": 2, "filters": {field: [1] * 5000}})
    assert refused.value.error_count() < 50


@pytest.mark.parametrize("field", ["order", "hidden"])
def test_a_long_list_of_unknown_columns_gets_a_short_refusal(field):
    with pytest.raises(ValidationError) as refused:
        _created({"schema_version": 2, "presentation": {field: ["otro"] * 5000}})
    assert refused.value.error_count() < 50


@every_reader
@every_version
@pytest.mark.parametrize("bound", ["amount_min", "amount_max"])
@pytest.mark.parametrize(
    ("typed", "kept"),
    [
        *((text, text) for text in ("10", "0", "-0", "0.5", "10.5", "10.50")),
        *(("010", "10"), ("00", "0"), ("-00", "-0"), ("00.50", "0.50")),
        ("0" * 40 + "1", "1"),
        ("0" * 4000 + "10.50", "10.50"),
        ("\x1c" * 50 + "1", "1"),
        (" 10 ", "10"),
        ("\n10.50\t", "10.50"),
        (" " * 500 + "1", "1"),
    ],
)
def test_an_amount_drops_the_spaces_and_zeros_that_do_not_count(
    read, version, bound, typed, kept
):
    filters = {"currencies": ["DOP"], bound: typed}
    assert getattr(read({"schema_version": version, "filters": filters}), bound) == kept


@every_reader
@every_version
@pytest.mark.parametrize("bound", ["amount_min", "amount_max"])
@pytest.mark.parametrize(
    "typed",
    ["", " ", "1.", ".5", "-1", "+1", "1,000", "9" * 41, "1" + " " * 40 + "1"],
)
def test_an_amount_that_is_no_amount_or_too_long_is_refused(read, version, bound, typed):
    filters = {"currencies": ["DOP"], bound: typed}
    with pytest.raises(ValidationError):
        read({"schema_version": version, "filters": filters})


@every_version
@pytest.mark.parametrize(
    "filters",
    [
        {"q": "9" * 10_000},
        {"currencies": ["9" * 10_000]},
        {"counterparties": ["9" * 10_000]},
        {"categories": ["9" * 10_000]},
        {"currencies": ["DOP"], "amount_min": "9" * 10_000},
        {"currencies": ["DOP"], "amount_max": "9" * 10_000},
    ],
)
def test_no_text_of_a_recipe_is_without_a_limit(version, filters):
    with pytest.raises(ValidationError):
        _created({"schema_version": version, "filters": filters})


@pytest.mark.parametrize("stored", STORED_BEFORE.values(), ids=STORED_BEFORE)
def test_a_recipe_stored_before_the_limits_loads_and_stays_the_same(stored):
    loaded = TypeAdapter(ViewRecipeInput).validate_python(stored)
    again = TypeAdapter(ViewRecipeInput).validate_python(loaded.model_dump(mode="json"))
    assert loaded == again


def test_a_stored_stage_list_drops_retired_stages_before_it_counts():
    stored = ["exported", "awaiting_approval", *CHOICES["review_stages"]] * 300
    assert (
        _stored({"filters": {"review_stages": stored}}).review_stages
        == (CHOICES["review_stages"])
    )


def test_the_published_recipe_names_a_limit_for_every_list():
    schemas = app.openapi()["components"]["schemas"]
    lists = {
        (name, field): schema.get("maxItems")
        for name in (
            *("ReportFilters", "ReportFiltersV2", "ViewFilters", "ViewFiltersV2"),
            *("Presentation", "ViewRecipe", "ViewRecipeV2", "ReportRequest"),
            *("ReportRequestV2", "CreateView", "UpdateView"),
        )
        for field, schema in schemas[name]["properties"].items()
        if schema.get("type") == "array"
    }
    assert None not in lists.values()
    closed = CHOICES | {"order": TABLE_COLUMNS, "hidden": TABLE_COLUMNS}
    for (_, field), limit in lists.items():
        assert limit == (len(closed[field]) if field in closed else 200)
