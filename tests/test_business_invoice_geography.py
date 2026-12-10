import pytest
from argus.domain.business.locations import bundled_locations


@pytest.mark.parametrize(
    "country, province, municipality, expected",
    [
        ("DO", "DO-01", "0101", {"province": "010000", "municipality": "010100"}),
        ("DO", "DO-03", "0301", {"province": "030000", "municipality": "030001"}),
        ("DO", "DO-09", "0905", {"province": "090000"}),
        ("DO", "DO-32", "0101", {"province": "320000"}),
        ("DO", "DO-32", "3299", {"province": "320000"}),
        ("DO", "DO-99", "9901", {}),
        ("DO", "Azua", "Azua", {}),
        ("US", "DO-01", "0101", {}),
    ],
)
def test_only_verified_fiscal_geographies_are_sent(
    country, province, municipality, expected
):
    from argus.domain.business.invoicing.geography import fiscal_location

    assert fiscal_location(country, province, municipality) == expected


def test_source_catalog_change_does_not_silently_expand_the_mapping(monkeypatch):
    from argus.domain.business.invoicing import geography

    changed = bundled_locations().model_copy(update={"version": "unverified"})
    monkeypatch.setattr(geography, "bundled_locations", lambda: changed)
    assert geography.fiscal_location("DO", "DO-01", "0101") == {}
