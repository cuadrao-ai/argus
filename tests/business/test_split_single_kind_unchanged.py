"""A receipt with one kind of line splits as #2307 locked it: the Tipo de
gasto sends the whole net to one side. The expected values were captured on
the base commit b6d45788c, before the mixed-receipt split existed."""

import json
from pathlib import Path

import pytest

from tests.business.split_cases import single_kind

GOLDEN = json.loads(
    (Path(__file__).parents[1] / "fixtures/servicios-bienes/single-kind-golden.json").read_text()
)


def test_every_captured_case_is_still_checked():
    assert set(single_kind()) == set(GOLDEN)


@pytest.mark.parametrize("case", sorted(GOLDEN))
def test_a_single_kind_receipt_splits_as_before(case):
    assert single_kind()[case] == GOLDEN[case]
