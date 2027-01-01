"""A Business holding every kind of receipt the receipt list and the Inicio
overview read: purchases in DOP and USD, credit notes, sales, receipts with no
comprobante, repeats, Personal marks, and accepted, pending, deleted and
restored rows. Each receipt goes through the product path: upload, the stub's
read, review and the owner's actions."""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from types import SimpleNamespace
from uuid import uuid4

from argus.domain.business import ledger
from argus.domain.business.fiscal_identity import rnc_check_digit_ok

from tests.business.receipt_stub import ReceiptStub, receipt_details, receipt_purchase
from tests.business.test_business_api import RECEIPT
from tests.business_accept_support import accepting
from tests.test_business_reading_setting_postgres import _reading, _upload
from tests.test_business_scope_switch_routes_postgres import API

SUPPLIER = "199990021"
#: The mix is dated in the last whole month and the one before it, so no day is
#: to come and none is old enough for the year check. ``october`` is the kind in
#: the earlier month.
_NEXT = ledger.today().replace(day=1)
_LAST = _NEXT - timedelta(days=1)
_BEFORE = _LAST.replace(day=1) - timedelta(days=1)
MONTH_KEY = f"{_LAST:%Y-%m}"
EARLIER_KEY = f"{_BEFORE:%Y-%m}"
MONTH = {"from": f"{MONTH_KEY}-01", "to": _LAST.isoformat()}
BOTH_MONTHS = {"from": f"{EARLIER_KEY}-01", "to": _LAST.isoformat()}
#: The one instant compared exports read at: the day after the mix's month.
EXPORTED_AT = datetime.combine(_NEXT, time(12), timezone.utc)


def undated(text: str) -> str:
    """``text`` with the mix's months by name, as a captured answer holds them,
    so the capture does not expire. The 606 writes a month without its dash."""

    for name, key in (("month", MONTH_KEY), ("earlier-month", EARLIER_KEY)):
        text = re.sub(rf"(?<!\d){key}(?=-)", f"<{name}>", text)
        text = re.sub(rf"(?<!\d){key.replace('-', '')}(?!\d)", f"<{name}>", text)
    return text


#: What each receipt is, by its position: how the read differs from a clean
#: DOP purchase of its own (by index and day), then the owner's actions.
KINDS = (
    ("purchase", lambda i, d: {}, ()),
    ("usd", lambda i, d: {"currency": "USD"}, ()),
    ("credit_note", lambda i, d: {"ncf": f"B04{i:08d}"}, ()),
    ("sale", lambda i, d: {}, ("venta",)),
    ("no_ncf", lambda i, d: {"ncf": None}, ()),
    ("accepted", lambda i, d: {}, ("approve",)),
    ("accepted_usd", lambda i, d: {"currency": "USD"}, ("approve",)),
    ("accepted_sale", lambda i, d: {}, ("venta", "approve")),
    ("deleted", lambda i, d: {}, ("delete",)),
    ("restored", lambda i, d: {}, ("delete", "restore")),
    ("accepted_deleted", lambda i, d: {}, ("approve", "delete")),
    ("accepted_restored", lambda i, d: {}, ("approve", "delete", "restore")),
    ("personal", lambda i, d: {}, ("personal", "approve")),
    ("repeat", lambda i, d: {"ncf": f"B01{i - 13:08d}"}, ()),
    ("october", lambda i, d: {"occurred_on": f"{EARLIER_KEY}-{d:02d}"}, ("approve",)),
)
#: Review bodies the owner sends, by action, from the dossier they have open.
REVIEWS = {
    "discount": lambda dossier: {
        "montos": {"discount": {"state": "known", "value": "100.00"}}
    },
    "declare": lambda dossier: {
        "purchase": {
            "category": "02",
            "payment_method": "01",
            "services_amount": str(Decimal(dossier["facts"]["amount"]["value"]) - 18),
        }
    },
}
def own_supplier(index: int) -> str:
    """A valid RNC that only receipt ``index`` names."""

    return next(
        rnc
        for check in range(10)
        if rnc_check_digit_ok(rnc := f"1310{index:04d}{check}")
    )


def _own(kind: tuple, of: int = 0) -> tuple:
    """``kind`` from the supplier of the receipt ``of`` places before it."""

    name, read, actions = kind
    return name, lambda i, d: {**read(i, d), "rnc": own_supplier(i - of)}, actions


#: ``KINDS`` and two Descuento kinds, ordered so the five receipts a seed
#: makes first (positions 1 to 5) are an accepted purchase, an accepted sale,
#: a Descuento, an open sale and an open purchase. Each accepted purchase has
#: a supplier of its own, as a month of 606 lines does, the repeat names the
#: supplier of the accepted purchase it repeats, and two kinds state their
#: tipo de gasto and forma de pago, so the 606 holds their lines.
SCALING_KINDS = (
    KINDS[0],
    _own(("accepted", lambda i, d: {}, ("declare", "approve"))),
    KINDS[7],
    ("discount", lambda i, d: {}, ("discount",)),
    KINDS[3],
    *KINDS[1:3],
    KINDS[4],
    _own(KINDS[6]),
    *KINDS[8:10],
    *(_own(kind) for kind in KINDS[10:13]),
    _own(KINDS[13], 13),
    _own(KINDS[14]),
    _own(("accepted_discount", lambda i, d: {}, ("discount", "declare", "approve"))),
)


class MixStub(ReceiptStub):
    """The stub's read chosen by the uploaded bytes, so uploads may run at
    once; bytes it was not told about get its current read."""

    def __init__(self) -> None:
        super().__init__()
        self.reads: dict[str, tuple[dict, list[dict]]] = {}

    async def extract(self, *, content: bytes, before_request=None, **kwargs):  # noqa: ANN001, ANN003, ANN201
        if before_request is not None:
            await before_request()
        digest = sha256(content).hexdigest()
        if digest in self.reads:
            self.details, self.rows = self.reads[digest]
        return await super().extract(content=content, **kwargs)


def _as(rig, person) -> SimpleNamespace:  # noqa: ANN001
    return SimpleNamespace(client=rig.client, alice=person)


def _post(rig, person, path: str, body: dict | None = None):  # noqa: ANN001, ANN202
    answer = rig.client.post(
        f"{API}{path}",
        json=body,
        headers={**person.headers, "Idempotency-Key": str(uuid4())},
    )
    assert answer.status_code == 200, (path, answer.text)
    return answer.json()


def _dossier(rig, person, receipt_id: str) -> dict:  # noqa: ANN001
    answer = rig.client.get(
        f"{API}/business/receipts/{receipt_id}", headers=person.headers
    )
    assert answer.status_code == 200, answer.text
    draft = answer.json()["draft_id"]
    assert draft is not None, answer.json()
    found = rig.client.get(
        f"{API}/business/drafts/{draft}/dossier", headers=person.headers
    )
    assert found.status_code == 200, found.text
    return found.json()


def _act(rig, person, receipt_id: str, action: str) -> None:  # noqa: ANN001
    dossier = _dossier(rig, person, receipt_id)
    draft = dossier["draft_id"]
    if action == "venta":
        answer = rig.client.patch(
            f"{API}/business/drafts/{draft}/review",
            json={"version": dossier["version"], "document_type": "venta"},
            headers={**person.headers, "Idempotency-Key": str(uuid4())},
        )
        assert answer.status_code == 200, answer.text
    elif action == "approve":
        _post(
            rig,
            person,
            f"/business/drafts/{draft}/approve",
            accepting(dossier, dossier["approval_action"]),
        )
    elif action in REVIEWS:
        answer = rig.client.patch(
            f"{API}/business/drafts/{draft}/review",
            json={"version": dossier["version"], **REVIEWS[action](dossier)},
            headers={**person.headers, "Idempotency-Key": str(uuid4())},
        )
        assert answer.status_code == 200, answer.text
    elif action == "personal":
        _post(
            rig,
            person,
            f"/business/drafts/{draft}/personal",
            {"version": dossier["version"], "personal": True},
        )
    else:
        _post(rig, person, f"/business/drafts/{draft}/{action}")


def stubbed(rig, index: int, read) -> bytes:  # noqa: ANN001
    """Bytes the stub reads as a clean fiscal receipt of its own amount,
    supplier line and comprobante, changed by ``read``."""

    day = 1 + index % 27
    details = {
        **receipt_details(),
        "merchant": f"FERRETERIA {index}",
        "subtotal": None,
        "total": f"{1000 + index}.{index % 100:02d}",
        "rnc": SUPPLIER,
        "ncf": f"B01{index:08d}",
        "itbis": "18.00",
        "occurred_on": f"{MONTH_KEY}-{day:02d}",
        **read(index, day),
    }
    content = RECEIPT + index.to_bytes(4, "big")
    rig.stub.reads[sha256(content).hexdigest()] = (
        details,
        [
            {
                **receipt_purchase(),
                "merchant": details["merchant"],
                "amount": details["total"],
                "currency": details["currency"],
                "occurred_on": details["occurred_on"],
            }
        ],
    )
    return content


def _read(rig, person, index: int, read) -> str:  # noqa: ANN001
    """One upload of ``stubbed`` bytes."""

    uploaded = _upload(_as(rig, person), stubbed(rig, index, read))
    assert uploaded.status_code == 200, uploaded.text
    return uploaded.json()["id"]


def _receipt(rig, person, index: int, kinds=KINDS) -> tuple[str, str]:  # noqa: ANN001
    kind, read, actions = kinds[index % len(kinds)]
    receipt_id = _read(rig, person, index, read)
    for action in actions:
        _act(rig, person, receipt_id, action)
    return receipt_id, kind


def seed(  # noqa: ANN001
    rig, person, count: int, *, first: int = 1, workers: int = 1, kinds=KINDS
) -> dict[str, str]:
    """``count`` receipts in ``person``'s Business, read on, every kind of
    ``kinds`` in turn; each receipt id with its kind. ``rig.stub`` is a
    ``MixStub``."""

    assert _reading(_as(rig, person), True).status_code == 200
    indexes = range(first, first + count)
    with ThreadPoolExecutor(workers) as pool:
        return dict(pool.map(lambda index: _receipt(rig, person, index, kinds), indexes))
