"""A test Business's tax id passes the API's own checks and is never handed
out twice, in one run or across runs that share a database."""

from __future__ import annotations

import subprocess
import sys

import pytest
from argus.domain.business.fiscal_identity import (
    cedula_check_digit_ok,
    filer_tax_id,
    rnc_check_digit_ok,
)

from tests.tax_id_support import business_cedula, business_rnc

DRAWS = 200


@pytest.mark.parametrize(
    ("draw", "kind", "check_digit_ok"),
    [(business_rnc, "rnc", rnc_check_digit_ok), (business_cedula, "cedula", cedula_check_digit_ok)],
)
def test_each_draw_is_a_new_number_the_profile_accepts(draw, kind, check_digit_ok) -> None:  # noqa: ANN001
    numbers = []
    for _ in range(DRAWS):
        number = draw()
        assert filer_tax_id(number, kind) == (kind, number)
        assert check_digit_ok(number), number
        numbers.append(number)
    assert len(set(numbers)) == DRAWS


def test_two_runs_with_the_same_seeds_draw_different_numbers() -> None:
    run = (
        "from faker import Faker\n"
        "Faker.seed(0)\n"
        "from tests.tax_id_support import business_cedula, business_rnc\n"
        "print(business_rnc(), business_cedula())\n"
    )
    first, second = (
        subprocess.run(
            [sys.executable, "-c", run], capture_output=True, text=True, check=True
        ).stdout.split()
        for _ in range(2)
    )
    assert first[0] != second[0] and first[1] != second[1], (first, second)
