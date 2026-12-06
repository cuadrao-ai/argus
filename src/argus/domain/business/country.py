"""The countries a Business can belong to, and what each one implies.

This registry is the one owner of which country rules apply to a Business.
Later work adds each country's fiscal schema here; no other module keeps a list.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import AfterValidator

from argus.domain.business.config import business_extra_countries_enabled


@dataclass(frozen=True)
class BusinessCountry:
    code: str
    currency: str
    #: Registros columns no Business of this country is offered, by key from
    #: `reporting_columns.COLUMNS`.
    omitted_columns: frozenset[str] = frozenset()


CountryCode = Literal["DO", "US", "CA"]

COUNTRIES: Mapping[str, BusinessCountry] = {
    country.code: country
    for country in (
        BusinessCountry("DO", "DOP"),
        BusinessCountry("US", "USD"),
        BusinessCountry("CA", "CAD"),
    )
}
DEFAULT_COUNTRY = "DO"


def business_country(code: str) -> BusinessCountry:
    return COUNTRIES[code]


def offered_countries() -> tuple[str, ...]:
    """The countries a new Business can be started in, default first. A saved
    Business keeps its country whether or not it is still offered."""
    if business_extra_countries_enabled():
        return (DEFAULT_COUNTRY, *(code for code in COUNTRIES if code != DEFAULT_COUNTRY))
    return (DEFAULT_COUNTRY,)


def _offered(code: str) -> str:
    if code not in offered_countries():
        raise ValueError("country is not offered for a new Business")
    return code


#: The country of a new Business: a registry code the server offers now.
OfferedCountryCode = Annotated[CountryCode, AfterValidator(_offered)]
