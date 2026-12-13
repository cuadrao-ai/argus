"""Registros and the «Lo que ves» file show the RNC and the NCF as saved, a
wrong one included, so a person sees what the status column names (#2862).
The normalized identity stays the key Registros groups and filters by."""

from __future__ import annotations

import csv
import io

import pytest
from argus.domain.business.fiscal_identity import normalized_taxpayer_id
from argus.domain.business.reporting_file import build_file
from argus.domain.business.reporting_projection import project
from faker import Faker

from tests.business.test_records_file import report, row, source, table
from tests.business.test_registros_notes import recorded
from tests.business.test_registros_notes import row as projected
from tests.business.test_sale_gaps import sale_for_buyer_check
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


#: Every kind of identifier a person or a read can save. Each one shows as
#: saved: a foreign ID and a malformed one have no normalized form to compare.
SAVED_IDENTIFIERS = pytest.mark.parametrize(
    "saved",
    [
        VALID,
        rule_table.cedula(fake.numerify("4#########")),
        "XZ9876543",
        BAD_DIGIT,
        SHORT,
        "AB-" + fake.numerify("#####"),
    ],
    ids=["rnc", "cedula", "foreign", "bad_check_digit", "short", "letters"],
)
#: A Business with no RNC, and one with an RNC that is not the saved one.
FILER = pytest.mark.parametrize(
    "filer", [None, rule_table.rnc(fake.numerify("1#######"))], ids=["no_rnc", "rnc"]
)


def sold_to(identity):
    """A B16 sale to the buyer ``identity``."""

    return supplier(sale_for_buyer_check("B16", True), identity, id_type="3")


def bought_from(identity):
    return supplier(purchase(), identity)


@SAVED_IDENTIFIERS
@FILER
@pytest.mark.parametrize("record", [bought_from, sold_to], ids=["purchase", "sale"])
def test_every_saved_identifier_shows_as_saved(record, filer, saved):
    shown = project(recorded(None, record(saved)), None, {}, filer)
    assert shown.counterparty_id == saved
    built = build_file(
        source(shown),
        table(
            report(currencies=["DOP"], record_families=[shown.family]),
            ("counterparty_id",),
            currencies="current",
            format="csv",
        ),
    )
    lines = list(csv.reader(io.StringIO(built.content.decode("utf-8-sig"))))
    assert lines[1][0] == saved


@pytest.mark.parametrize(
    "printed",
    [lambda rnc: rnc, lambda rnc: f"{rnc[0]}-{rnc[1:3]}-{rnc[3:8]}-{rnc[8]}"],
    ids=["digits", "hyphens"],
)
def test_a_sale_hides_only_the_issuers_own_rnc(printed):
    issuer = rule_table.rnc(fake.numerify("1#######"))
    sale = project(recorded(None, sold_to(printed(issuer))), None, {}, issuer)
    assert (sale.counterparty_id, sale.counterparty_key) == (None, None)
    bought = project(recorded(None, bought_from(printed(issuer))), None, {}, issuer)
    assert (bought.counterparty_id, bought.counterparty_key) == (issuer, issuer)
