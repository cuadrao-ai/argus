"""A saved view holds the tab, filters, columns and order. The month chooser
alone owns the period, so a view never holds one (#2918)."""

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from argus.api.main import app
from argus.domain.business.reporting_views import CreateView, SavedView, UpdateView

PERIODS = (
    {"kind": "latest_month"},
    {"kind": "custom", "from_date": "2026-01-01", "to_date": "2026-01-31"},
)
RECIPES = (
    lambda period: {"filters": {"period": period, "q": "pena"}},
    lambda period: {
        "schema_version": 2,
        "filters": {"period": period, "currencies": ["DOP"], "has_document": False},
        "sort": "amount_desc",
    },
)


@pytest.mark.parametrize("period", PERIODS)
@pytest.mark.parametrize("recipe", RECIPES)
def test_create_and_update_drop_the_period_and_keep_the_rest(period, recipe):
    sent = recipe(period)
    for command in (
        CreateView(name="Sin documento", recipe=sent),
        UpdateView(name="Sin documento", recipe=sent, expected_version=1),
    ):
        stored = command.model_dump(mode="json")["recipe"]
        assert "period" not in stored["filters"]
        for key, value in sent["filters"].items():
            if key != "period":
                assert stored["filters"][key] == value
        assert stored["sort"] == sent.get("sort", "date_desc")


@pytest.mark.parametrize("period", PERIODS)
@pytest.mark.parametrize("recipe", RECIPES)
def test_a_period_still_stored_is_ignored_on_read(period, recipe):
    now = datetime.now(timezone.utc)
    row = {
        "id": uuid4(),
        "name": "Vieja",
        "recipe": recipe(period),
        "version": 1,
        "created_at": now,
        "updated_at": now,
    }
    answered = SavedView.model_validate(row).model_dump(mode="json")["recipe"]
    assert "period" not in answered["filters"]


def test_the_published_view_contract_has_no_period():
    schemas = app.openapi()["components"]["schemas"]

    def filters_of(name: str) -> set[str]:
        recipes = schemas[name]["properties"]["recipe"]
        refs = [
            option["$ref"] for option in recipes.get("oneOf", recipes.get("anyOf", []))
        ]
        assert refs, name
        properties: set[str] = set()
        for ref in refs:
            recipe = schemas[ref.rsplit("/", 1)[-1]]
            filters = recipe["properties"]["filters"]
            filters = (
                schemas[filters.get("$ref", "").rsplit("/", 1)[-1]]
                if "$ref" in filters
                else filters
            )
            properties |= set(filters["properties"])
        return properties

    for name in ("SavedView", "CreateView", "UpdateView"):
        fields = filters_of(name)
        assert "currencies" in fields
        assert "period" not in fields
