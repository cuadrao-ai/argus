"""Made-up DGII tax ids for tests, valid by the app's own check-digit rules."""

from __future__ import annotations

from argus.domain.business.fiscal_identity import (
    cedula_check_digit_ok,
    rnc_check_digit_ok,
)
from faker import Faker


def fake_rnc(faker: Faker) -> str:
    """A made-up RNC whose check digit holds, by the rule's own owner."""

    body = faker.numerify("1#######")
    return next(
        body + digit for digit in "0123456789" if rnc_check_digit_ok(body + digit)
    )


# Only one open Business may hold a tax id, so a test Business needs a number no
# other test has used. The ``faker`` fixture reseeds before each test and
# ``Faker.seed`` reseeds every shared instance, so this one seeds itself from the
# OS and hands out each number once.
_DRAWS = Faker()
_DRAWS.seed_instance()


def business_rnc() -> str:
    """An RNC for a test Business that no other test in this run registers."""

    return fake_rnc(_DRAWS.unique)


def business_cedula() -> str:
    """A cédula for a test Business that no other test in this run registers."""

    body = _DRAWS.unique.numerify("4#########")
    return next(
        body + digit for digit in "0123456789" if cedula_check_digit_ok(body + digit)
    )
