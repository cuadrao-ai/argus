"""The one rule for a Business that takes a sender's files (#2952)."""

from __future__ import annotations

import pytest
from argus.domain.business.contracts.dgii import TaxId
from argus.domain.ingestion.whatsapp.senders import takes_files

from tests.tax_id_support import business_rnc


@pytest.mark.parametrize(
    ("saved", "prepares", "reading", "asked"),
    [
        (True, True, True, ["tax_id", "prepares", "reading"]),
        (False, True, True, ["tax_id"]),
        (True, False, True, ["tax_id", "prepares"]),
        (True, True, False, ["tax_id", "prepares", "reading"]),
    ],
    ids=["takes", "no RNC", "may not prepare", "reading off"],
)
def test_a_business_takes_files_only_when_every_owner_agrees(
    saved: bool, prepares: bool, reading: bool, asked: list[str]
) -> None:
    tax_id = TaxId(type="rnc", value=business_rnc())
    calls: list[str] = []

    def answer(name: str, value: object) -> object:
        calls.append(name)
        return value

    taken = takes_files(
        lambda: answer("tax_id", tax_id if saved else None),
        lambda: answer("prepares", prepares),
        lambda: answer("reading", reading),
    )

    assert taken == ((tax_id, True, True) if saved and prepares and reading else None)
    assert calls == asked
