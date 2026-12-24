from datetime import date

import pytest
from argus.domain.business.invoicing.numbering import RangeInput
from faker import Faker
from pydantic import ValidationError

fake = Faker()


def grant(kind="E31", first=1, last=10, expires_on=date(2029, 12, 31), **kwargs):
    return RangeInput(
        **{
            "kind": kind,
            "first_number": f"{kind}{first:010d}",
            "last_number": f"{kind}{last:010d}",
            "expires_on": expires_on,
            "authorization_number": fake.bothify("DG-#####"),
            **kwargs,
        }
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"kind": "E40"},
        {"first": 0},
        {"first": 11},
        {"first_number": "E310000001"},
        {"last_number": "E320000000010"},
        {"last_number": "E31000000000１"},
        {"expires_on": None},
        {"authorization_number": " "},
    ],
)
def test_invalid_grant_is_refused_before_any_write(changes):
    with pytest.raises(ValidationError):
        grant(**changes)


def test_consumer_grant_needs_no_expiry():
    assert grant("E32", expires_on=None).expires_on is None
