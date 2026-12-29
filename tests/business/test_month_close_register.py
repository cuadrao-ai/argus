"""The month close asks the DGII register through what Registros read of it:
a number Registros asked for is answered from that read, on the register or
not, and the numbers it did not ask for are read in one statement, sent when
the first of them is asked for."""

from __future__ import annotations

from argus.domain.business.month_close_store import _Register
from argus.domain.business.rnc_registry import DGII_RNC_LOOKUPS, registry_snapshot


class Listing:
    """A cursor on a register that lists ``listed``, each number with how the
    register verifies it."""

    def __init__(self, listed: dict[str, str]) -> None:
        self.listed = listed
        self.sent: list[tuple[str, list[str]]] = []
        self._rows: list[dict] = []

    def execute(self, statement: str, params: tuple) -> None:
        (asked,) = params
        self.sent.append((statement, sorted(asked)))
        self._rows = [
            {
                "asked": number,
                "rnc": number if number in self.listed else None,
                "name": "FERRETERIA REGISTRADA",
                "trade_name": None,
                "status": "ACTIVO",
                "file_date": None,
                "verification": self.listed.get(number),
                "loaded": True,
            }
            for number in asked
        ]

    def fetchall(self) -> list[dict]:
        return self._rows


def test_the_month_close_reads_once_what_registros_did_not_ask_the_register(faker) -> None:  # noqa: ANN001
    supplier, suspended, unlisted, client, stranger, late = (
        faker.unique.numerify("1########") for _ in range(6)
    )
    cursor = Listing(
        {supplier: "verificado", suspended: "no_activo", client: "verificado"}
    )
    read = registry_snapshot(cursor, [supplier, suspended, unlisted])
    cursor.sent.clear()
    register = _Register(
        cursor, read, {supplier, suspended, unlisted, client, stranger}
    )

    assert [register.lookup(number).verification for number in (supplier, suspended)] == [
        "verificado",
        "no_activo",
    ]
    assert register.lookup(unlisted) is None
    assert cursor.sent == []

    assert register.lookup(client).verification == "verificado"
    assert register.lookup(stranger) is None
    assert cursor.sent == [(DGII_RNC_LOOKUPS, sorted([client, stranger]))]

    # A number no record named is still the register's answer, not a guess.
    cursor.listed[late] = "no_activo"
    assert register.lookup(late).verification == "no_activo"
