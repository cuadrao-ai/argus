"""Registros and the «Lo que ves» file show the RNC and the NCF as saved, a
wrong one included, so a person sees what the status column names (#2862).
The normalized identity stays the key Registros groups and filters by."""

from __future__ import annotations

import csv
import io

import pytest
from argus.domain.business.fiscal_identity import normalized_taxpayer_id
from argus.domain.business.reporting_file import build_file
from faker import Faker

from tests.business.test_records_file import report, row, source, table
from tests.business.test_registros_notes import recorded
from tests.business.test_registros_notes import row as projected
from tests.dgii import test_606_rule_table as rule_table
from tests.dgii.test_606_review_and_rnc import purchase, supplier, with_ncf

fake = Faker("es_MX")
Faker.seed(2862)
VALID = rule_table.rnc(fake.numerify("9#######"))
#: The same RNC with its check digit off by one.
BAD_DIGIT = VALID[:8] + str((int(VALID[8]) + 1) % 10)
SHORT = fake.numerify("9######")
NCF = "B01" + fake.numerify("########")
SAVED = pytest.mark.parametrize(
    ("rnc", "ncf"),
    [(VALID, NCF), (BAD_DIGIT, NCF), (SHORT, NCF), (VALID, NCF[:-2])],
    ids=["valid", "bad_check_digit", "short_rnc", "short_ncf"],
)


@SAVED
def test_a_registros_row_shows_the_rnc_and_ncf_as_saved(rnc, ncf):
    approved = with_ncf(supplier(purchase(), rnc), ncf)
    shown = projected(recorded(None, approved), None)
    assert (shown.counterparty_id, shown.fiscal_number) == (rnc, ncf)
    assert shown.counterparty_key == normalized_taxpayer_id(rnc)


@SAVED
def test_lo_que_ves_writes_the_rnc_and_ncf_as_saved(rnc, ncf):
    record = row(fake, counterparty_id=rnc, counterparty_key=None, fiscal_number=ncf)
    built = build_file(
        source(record),
        table(
            report(currencies=["DOP"]),
            ("counterparty_id", "fiscal_number"),
            currencies="current",
            format="csv",
        ),
    )
    lines = list(csv.reader(io.StringIO(built.content.decode("utf-8-sig"))))
    assert lines[1] == [rnc, record.title, ncf]
