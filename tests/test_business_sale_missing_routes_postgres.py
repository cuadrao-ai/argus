"""Over HTTP, on the real app, Auth and Postgres: Registros counts what an
accepted sale is missing as it counts a purchase's. A sale with no Tipo de
ingreso and no Forma de pago shows two missing in its row, the Faltan datos
tile and the filter, and filling both clears it."""

from __future__ import annotations

import pytest

from tests.test_business_approve_unpaid_postgres import (
    BUYER_OR_SUPPLIER,
    SIDE,
    _declaration,
    _get,
    _recorded,
    pytestmark,
    world,
)
from tests.test_business_fiscal_routes_postgres import _review
from tests.test_business_scope_switch_routes_postgres import API

__all__ = ["pytestmark", "world"]


@pytest.fixture(autouse=True)
def _typed_notes(typed_notes_on: None) -> None:
    """These flows start a draft by typing a note: typed notes on."""


def _registros(world, **filters) -> dict:  # noqa: ANN001
    answer = world.client.post(
        f"{API}/business/reports/query",
        json={"filters": filters},
        headers=world.alice.headers,
    )
    assert answer.status_code == 200, answer.text
    return answer.json()


def _standing(world, family: str) -> tuple:  # noqa: ANN001
    """The family's one row (ready, missing), the Faltan datos count, and the
    rows the "Faltan datos" filter keeps."""

    whole = _registros(world, record_families=[family])
    [row] = whole["items"]
    held = _registros(world, record_families=[family], ready=False)
    return (
        (row["ready"], tuple(row["missing"])),
        whole["overview"]["not_ready"],
        [item["row_id"] for item in held["items"]] == [row["row_id"]],
    )


def _answer(world, draft: str, body: dict) -> None:  # noqa: ANN001
    version = _get(world, f"/business/drafts/{draft}/dossier").json()["version"]
    answer = _review(world, draft, {"version": version, **body}, world.alice.headers)
    assert answer.status_code == 200, answer.text


def test_an_accepted_sale_counts_its_two_missing_until_they_are_filled(world) -> None:  # noqa: ANN001
    ncf = "B0100000031"
    draft, _ = _recorded(world, "income", ncf)

    assert _standing(world, "sale") == (
        (False, ("income_type_missing", "payment_method_missing")),
        1,
        True,
    )

    fiscal = {"rnc": BUYER_OR_SUPPLIER, "ncf": ncf, "itbis": "180.00"}
    _answer(
        world,
        draft,
        {
            "dgii": {
                "fiscal": fiscal,
                "declaration": _declaration("income", income_type="1"),
            }
        },
    )
    assert _standing(world, "sale")[0] == (False, ("payment_method_missing",))

    _answer(world, draft, {"sale_payment_form": "cash"})
    whole = _registros(world, record_families=["sale"])
    [row] = whole["items"]
    assert (row["ready"], row["missing"], whole["overview"]["not_ready"]) == (True, [], 0)
    assert _registros(world, record_families=["sale"], ready=False)["items"] == []


def test_an_accepted_purchase_still_counts_its_two_missing(world) -> None:  # noqa: ANN001
    _recorded(world, "expense", "B0100000032", **SIDE)

    assert _standing(world, "purchase") == (
        (False, ("expense_type_missing", "payment_method_missing")),
        1,
        True,
    )
