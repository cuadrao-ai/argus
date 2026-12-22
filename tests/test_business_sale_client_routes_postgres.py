"""Over HTTP on the real app, Auth and Postgres: a sale's client is its
counterparty on every path. Every list names the saved counterparty, a type
change in review applies the same rule to the stored read, and so does the
recheck after the Business saves its first RNC. A person's own name or RNC
stays on each path. A local stub stands in for the provider."""

from __future__ import annotations

from faker import Faker

from tests import test_business_document_type_postgres as documents
from tests.business.receipt_stub import receipt_date, receipt_details, receipt_purchase
from tests.business.sale_client_support import (
    CLIENT_RNC,
    OTHER_CLIENT_RNC,
    SUPPLIER_RNC,
)
from tests.tax_id_support import business_rnc
from tests.test_business_scope_switch_routes_postgres import API

pytestmark = documents.pytestmark
web = documents.web
BUSINESS_RNC = business_rnc()
fake = Faker("es")
TOTAL = "2360.00"


def _upload(
    web,  # noqa: ANN001
    *,
    issuer: tuple[str, str | None],
    buyer: tuple[str | None, str | None],
) -> dict:
    """One read document that prints ``issuer`` and ``buyer`` as (name, RNC)."""

    occurred_on = receipt_date()
    web.stub.rows = [
        {
            **receipt_purchase(),
            "amount": TOTAL,
            "occurred_on": occurred_on,
            "merchant": issuer[0],
        }
    ]
    web.stub.details = {
        **receipt_details(),
        "merchant": issuer[0],
        "occurred_on": occurred_on,
        "total": TOTAL,
        "subtotal": None,
        "tax": None,
        "items": [],
        "rnc": issuer[1],
        "buyer_name": buyer[0],
        "buyer_rnc": buyer[1],
        "ncf": "B0100000002",
    }
    web.uploads += 1
    uploaded = web.client.post(
        f"{API}/business/receipts",
        content=documents.RECEIPT + web.uploads.to_bytes(2, "big"),
        headers={
            **documents._headers(web),
            "Content-Type": "image/png",
            "X-Document-Filename": "documento.png",
        },
    )
    assert uploaded.status_code == 200, uploaded.text
    return documents._receipt(web, uploaded.json()["id"])


def _get(web, path: str, **params) -> dict:  # noqa: ANN001
    answer = web.client.get(f"{API}{path}", params=params, headers=web.alice.headers)
    assert answer.status_code == 200, (path, answer.text)
    return answer.json()


def _party(web, draft_id: str) -> tuple:  # noqa: ANN001
    """The record's type, counterparty name and RNC as the dossier shows them."""

    view = documents._dossier(web, draft_id)
    name, rnc = view["facts"]["counterparty"], view["facts"]["fiscal"]["rnc"]
    return (view["document_type"], name.get("value"), rnc.get("value"))


def _retype(web, draft_id: str, document_type: str) -> dict:  # noqa: ANN001
    answer = documents._review(web, draft_id, {"document_type": document_type})
    assert answer.status_code == 200, answer.text
    return answer.json()


def test_every_list_names_a_sales_client(web) -> None:  # noqa: ANN001
    documents._own_rnc(web, BUSINESS_RNC)
    own, client = fake.unique.company(), fake.unique.company()
    receipt = _upload(web, issuer=(own, BUSINESS_RNC), buyer=(client, CLIENT_RNC))
    draft = receipt["draft_id"]
    assert _party(web, draft) == ("venta", client, CLIENT_RNC)
    [row] = [
        item
        for item in _get(web, "/business/receipts", view="all")["items"]
        if item["id"] == receipt["id"]
    ]
    [hit] = _get(web, "/business/search", q=client)["groups"][0]["rows"]
    [update] = [
        item
        for item in _get(web, "/business/updates")["items"]
        if item["receipt_id"] == receipt["id"]
    ]
    titles = {
        "Bandeja": row["title"],
        "Bandeja merchant": row["merchant"],
        "receipt": receipt["title"],
        "receipt merchant": receipt["merchant"],
        "dossier": documents._dossier(web, draft)["title"],
        "search": hit["title"],
        "updates": update["label"],
    }
    assert titles == dict.fromkeys(titles, client)

    day = documents._dossier(web, draft)["facts"]["occurred_on"]["value"]
    facts = documents._facts("income", TOTAL, day, documents._account(web))
    del facts["counterparty"]
    sale = {**documents.SALE_607, "fiscal": {**documents.SALE_607["fiscal"], "rnc": CLIENT_RNC}}
    reviewed = documents._review(web, draft, {"facts": facts, "dgii": sale})
    assert reviewed.status_code == 200, reviewed.text
    assert reviewed.json()["approval_available"] is True, reviewed.json()["blockers"]
    documents._approve(web, draft, "record_income")
    [saved] = _get(web, "/business/expenses", **{"from": day, "to": day, "kind": "income"})["items"]
    found = _get(web, "/business/search", q=client)
    [report] = web.client.post(
        f"{API}/business/reports/query", json={}, headers=web.alice.headers
    ).json()["items"]
    recorded = {
        "Registros": report["title"],
        "Registros counterparty": report["counterparty"],
        "saved list": saved["merchant"],
        "saved search": next(
            (
                row["title"]
                for group in found["groups"]
                if group["kind"] == "ventas"
                for row in group["rows"]
                if row["id"] == saved["id"]
            ),
            None,
        ),
    }
    assert recorded == dict.fromkeys(recorded, client)


def test_a_retype_applies_the_client_rule_both_ways(web) -> None:  # noqa: ANN001
    """Read before the Business had a number: a receipt from the Business
    itself. Made a Venta, it names the client; made a receipt again, the issuer."""

    own, client = fake.unique.company(), fake.unique.company()
    receipt = _upload(web, issuer=(own, BUSINESS_RNC), buyer=(client, CLIENT_RNC))
    draft = receipt["draft_id"]
    assert _party(web, draft) == ("recibo", own, BUSINESS_RNC)
    _retype(web, draft, "venta")
    assert _party(web, draft) == ("venta", client, CLIENT_RNC)
    [row] = [
        item
        for item in _get(web, "/business/receipts", view="all")["items"]
        if item["id"] == receipt["id"]
    ]
    assert row["title"] == client
    _retype(web, draft, "recibo")
    assert _party(web, draft) == ("recibo", own, BUSINESS_RNC)


def test_a_retype_of_a_supplier_receipt_back_gives_the_supplier(web) -> None:  # noqa: ANN001
    documents._own_rnc(web, BUSINESS_RNC)
    supplier = fake.unique.company()
    receipt = _upload(web, issuer=(supplier, SUPPLIER_RNC), buyer=(None, BUSINESS_RNC))
    draft = receipt["draft_id"]
    assert _party(web, draft) == ("recibo", supplier, SUPPLIER_RNC)
    _retype(web, draft, "venta")
    _retype(web, draft, "recibo")
    assert _party(web, draft) == ("recibo", supplier, SUPPLIER_RNC)


def test_the_first_business_rnc_makes_a_sale_name_its_client(web) -> None:  # noqa: ANN001
    own, client = fake.unique.company(), fake.unique.company()
    receipt = _upload(web, issuer=(own, BUSINESS_RNC), buyer=(client, CLIENT_RNC))
    draft = receipt["draft_id"]
    assert _party(web, draft) == ("recibo", own, BUSINESS_RNC)
    documents._own_rnc(web, BUSINESS_RNC)
    assert _party(web, draft) == ("venta", client, CLIENT_RNC)
    assert documents._receipt(web, receipt["id"])["title"] == client


def _person_names(web, draft_id: str, name: str) -> None:  # noqa: ANN001
    named = documents._review(
        web, draft_id, {"facts": {"counterparty": {"state": "known", "value": name}}}
    )
    assert named.status_code == 200, named.text


def _person_numbers(web, draft_id: str, rnc: str) -> None:  # noqa: ANN001
    venta = documents._dossier(web, draft_id)["document_type"] == "venta"
    fiscal = documents.SALE_607 if venta else documents.PURCHASE_606
    numbered = documents._review(
        web, draft_id, {"dgii": {**fiscal, "fiscal": {**fiscal["fiscal"], "rnc": rnc}}}
    )
    assert numbered.status_code == 200, numbered.text


def test_a_persons_name_and_rnc_survive_each_retype(web) -> None:  # noqa: ANN001
    own, client, typed = fake.unique.company(), fake.unique.company(), fake.unique.company()
    both = _upload(web, issuer=(own, BUSINESS_RNC), buyer=(client, CLIENT_RNC))["draft_id"]
    _person_names(web, both, typed)
    _person_numbers(web, both, OTHER_CLIENT_RNC)
    _retype(web, both, "venta")
    assert _party(web, both) == ("venta", typed, OTHER_CLIENT_RNC)
    _retype(web, both, "recibo")
    assert _party(web, both) == ("recibo", typed, OTHER_CLIENT_RNC)

    named = _upload(web, issuer=(own, BUSINESS_RNC), buyer=(client, CLIENT_RNC))["draft_id"]
    _person_names(web, named, typed)
    _retype(web, named, "venta")
    assert _party(web, named) == ("venta", typed, CLIENT_RNC)
    _retype(web, named, "recibo")
    assert _party(web, named) == ("recibo", typed, BUSINESS_RNC)


def test_a_persons_name_and_rnc_survive_the_recheck(web) -> None:  # noqa: ANN001
    own, client, typed = fake.unique.company(), fake.unique.company(), fake.unique.company()
    named = _upload(web, issuer=(own, BUSINESS_RNC), buyer=(client, CLIENT_RNC))["draft_id"]
    _person_names(web, named, typed)
    numbered = _upload(web, issuer=(own, BUSINESS_RNC), buyer=(client, CLIENT_RNC))["draft_id"]
    _person_numbers(web, numbered, OTHER_CLIENT_RNC)
    documents._own_rnc(web, BUSINESS_RNC)
    assert _party(web, named) == ("venta", typed, CLIENT_RNC)
    # The document prints the Business as its issuer, whatever RNC a person
    # wrote over it: a sale, and the person's RNC is its client's.
    assert _party(web, numbered) == ("venta", client, OTHER_CLIENT_RNC)
