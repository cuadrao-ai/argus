"""The reading of both files is the record's reading. Only a value a person
set survives it: no value of an earlier reading is mixed into this one."""

from uuid import UUID

import pytest
from argus.domain.business.contracts.facts import (
    BusinessFacts,
    FiscalFacts,
    Known,
    OwnerDoesNotKnow,
    Unknown,
)
from argus.domain.business.receipt_parts import keep_person_set

OLD = UUID(int=1)
PAIR = UUID(int=2)
PERSON = UUID(int=3)


def known(value: object, source: UUID, origin: str = "extracted") -> Known:
    return Known(value=value, origin=origin, source_ids=(source,))


def test_a_value_of_the_earlier_reading_never_fills_what_the_pair_left_empty() -> None:
    current = BusinessFacts(
        amount=known("100.00", OLD),
        counterparty=known("Colmado Luna", OLD),
        fiscal=FiscalFacts(rnc=known("101010101", OLD), ncf=known("B0100000001", OLD)),
    )
    read = BusinessFacts(amount=known("250.00", PAIR))

    assert keep_person_set(read, current) == read


@pytest.mark.parametrize("origin", ["member_set", "owner_stated"])
def test_a_value_a_person_set_stays(origin: str) -> None:
    typed = known("175.50", PERSON, origin)
    current = BusinessFacts(amount=typed, counterparty=known("Colmado Luna", OLD))
    read = BusinessFacts(
        amount=known("250.00", PAIR), counterparty=known("Ferretería Sol", PAIR)
    )

    kept = keep_person_set(read, current)

    assert kept.amount == current.amount
    assert kept.amount.origin == origin
    assert kept.counterparty == read.counterparty


def test_an_answer_that_the_person_does_not_know_stays() -> None:
    answer = OwnerDoesNotKnow(origin="member_set", source_ids=(PERSON,))
    current = BusinessFacts(counterparty=answer)
    read = BusinessFacts(counterparty=known("Ferretería Sol", PAIR))

    assert keep_person_set(read, current).counterparty == current.counterparty


def test_a_fiscal_value_a_person_set_stays_beside_the_ones_the_pair_read() -> None:
    typed = known("B0100000777", PERSON, "member_set")
    current = BusinessFacts(
        fiscal=FiscalFacts(rnc=known("101010101", OLD), ncf=typed, itbis=known("18.00", OLD))
    )
    read = BusinessFacts(
        fiscal=FiscalFacts(rnc=known("131313131", PAIR), ncf=known("B0100000002", PAIR))
    )

    fiscal = keep_person_set(read, current).fiscal

    assert fiscal is not None
    assert fiscal.ncf == current.fiscal.ncf
    assert fiscal.rnc == read.fiscal.rnc
    assert fiscal.itbis == Unknown()


def test_a_fiscal_value_a_person_set_stays_when_the_pair_read_none() -> None:
    typed = known("B0100000777", PERSON, "member_set")
    current = BusinessFacts(fiscal=FiscalFacts(ncf=typed, rnc=known("101010101", OLD)))

    fiscal = keep_person_set(BusinessFacts(), current).fiscal

    assert fiscal == FiscalFacts(ncf=current.fiscal.ncf)


def test_fiscal_values_only_an_earlier_reading_gave_do_not_stay() -> None:
    current = BusinessFacts(fiscal=FiscalFacts(rnc=known("101010101", OLD)))

    assert keep_person_set(BusinessFacts(), current).fiscal is None
