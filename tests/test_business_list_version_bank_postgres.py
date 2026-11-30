"""Bank writes that change the por igualar count move the list version, over
HTTP on the real app, Auth and Postgres."""

from __future__ import annotations

from tests.test_business_bank_movements_postgres import (
    _checking,
    _import,
    _movements,
    _statement,
    bank,  # noqa: F401
)
from tests.test_business_bank_outcomes_postgres import _line, _ok, _post
from tests.test_business_open_items_postgres import _record
from tests.test_business_scope_switch_routes_postgres import (  # noqa: F401
    API,
    web,
)
from tests.test_business_scope_switch_routes_postgres import (
    pytestmark as _local_supabase,
)

pytestmark = _local_supabase


def test_import_igualar_and_desigualar_each_move_the_version(
    bank, typed_notes_on, settlement_on  # noqa: ANN001, F811
) -> None:
    owner, receipts = bank.alice.headers, f"{API}/business/receipts"
    checking = _checking(bank)
    record = _record(bank, checking, "expense", "150", "DOP", "2026-10-12", "Banco")
    held = [bank.client.get(receipts, headers=owner).headers["etag"]]

    def moved(step: str) -> None:
        again = bank.client.get(receipts, headers={**owner, "If-None-Match": held[-1]})
        assert again.status_code == 200, f"{step} left the list version as it was"
        held.append(again.headers["etag"])

    _import(bank, checking, _statement([("12/10/2026", "COMISION", "150.00", "")]))
    moved("a statement import")
    line = _line(_movements(bank, owner), "COMISION")
    _ok(_post(bank, f"/movements/{line['id']}/match", owner, {"activity_id": record}))
    moved("igualar")
    _ok(_post(bank, f"/movements/{line['id']}/unmatch", owner))
    moved("desigualar")
