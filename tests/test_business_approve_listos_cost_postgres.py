"""The batch uses one approval path per draft, without a separate kind lookup."""

import pytest

from tests import test_business_listos_postgres as listos
from tests.test_db_timing_postgres import _access_lines, _logged

pytestmark = listos.pytestmark
people = listos.people
rig = listos.rig


def test_ten_ready_receipts_stay_within_the_approval_statement_budget(rig) -> None:  # noqa: ANN001
    items = [listos._named(rig, listos._read(rig)) for _ in range(10)]
    with _access_lines() as lines:
        answer = listos._approve_many(rig, items)

    assert listos._results(answer) == [("applied", None)] * 10
    [line] = lines
    assert 0 < _logged(line)["db_queries"] <= 1042


@pytest.mark.parametrize(
    ("original", "changed", "action"),
    [("recibo", "venta", "record_income"), ("venta", "recibo", "record_expense")],
)
def test_replay_uses_the_receipt_kind_after_the_draft_changes_kind(
    rig, faker, original: str, changed: str, action: str  # noqa: ANN001
) -> None:
    item = listos._named(rig, listos._read(rig, {"ncf": None}))
    if original == "venta":
        saved = listos._review(rig, item, {"document_type": original})
        item = {**item, "version": saved["version"]}
    key = faker.uuid4()
    first = listos._approve_many(rig, [item], key)
    assert listos._results(first) == [("refused", "not_listo")]

    retyped = listos._review(rig, item, {"document_type": changed})
    assert retyped["approval_action"] == action
    assert listos._approve_many(rig, [item], key).json() == first.json()
