"""HTTP contract of the single grouped Business search response."""

from faker import Faker

from tests.business.receipt_stub import ReceiptStub
from tests.business.test_business_api import Owner, alice, prepared  # noqa: F401


def test_query_bounds(alice: Owner) -> None:  # noqa: F811
    refused = [
        alice.get("/search"),
        alice.get("/search", q=""),
        alice.get("/search", q="x" * 513),
    ]
    assert [r.status_code for r in refused] == [422] * 3


def test_removed_paging_parameters_do_not_select_a_different_response(
    alice: Owner,  # noqa: F811
) -> None:
    answer = alice.get("/search", q="caja", limit="1", kind="accounts", cursor="old")
    assert answer.status_code == 200, answer.text
    assert answer.json() == {"groups": []}


def test_undrafted_receipt_title_reads_the_merchant_even_without_editable_fields(
    alice: Owner, stub: ReceiptStub, faker: Faker  # noqa: F811
) -> None:
    merchant = faker.company()
    stub.details["merchant"] = merchant
    stub.rows = []
    receipt_id = prepared(alice)
    detail = alice.detail(receipt_id)
    assert detail["draft_id"] is None and detail["merchant"] is None
    assert detail["evidence"]["merchant"] == merchant
    [summary] = alice.get("/receipts", view="all").json()["items"]
    assert detail["title"] == summary["title"] == merchant
