"""Receipts one Business uploads, each read by the stub and built into a
record through the product path: a 606 purchase with ITBIS, a receipt of
goods and services, a credit note, several purchases on one receipt, a USD
purchase, one with no comprobante, a repeat, and two reads the hand-off
refuses. Synthetic, the same on every run."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from typing import Any

from faker import Faker

from tests.business.receipt_stub import receipt_details, receipt_purchase
from tests.business.test_business_api import RECEIPT
from tests.business_list_mix import MONTH_KEY, _as, _upload, own_supplier

_fake = Faker("es")
_fake.seed_instance(2952)
#: One supplier name for each receipt, by its place.
SUPPLIERS = tuple(f"{_fake.unique.last_name()} {_fake.unique.last_name()} SRL".upper() for _ in range(12))
DAY = MONTH_KEY + "-{:02d}"


def _purchase(details: dict[str, Any], **changes: Any) -> dict[str, Any]:
    return {
        **receipt_purchase(),
        "merchant": details["merchant"],
        "amount": details["total"],
        "currency": details["currency"],
        "occurred_on": details["occurred_on"],
        **changes,
    }


def _fiscal(index: int, **changes: Any) -> dict[str, Any]:
    """A clean fiscal purchase of its own supplier, amount and comprobante."""

    return {
        **receipt_details(),
        "merchant": SUPPLIERS[index],
        "items": [],
        "subtotal": f"{1000 + index}.00",
        "tax": None,
        "itbis": f"{(1000 + index) * 18 // 100}.{(1000 + index) * 18 % 100:02d}",
        "total": f"{(1000 + index) * 118 // 100}.{(1000 + index) * 118 % 100:02d}",
        "rnc": own_supplier(index),
        "ncf": f"B01{index:08d}",
        "payment_form": "01",
        "occurred_on": DAY.format(index),
        **changes,
    }


@dataclass(frozen=True)
class Case:
    name: str
    details: dict[str, Any]
    rows: list[dict[str, Any]]
    #: What the read says of itself.
    readable: bool = True
    complete: bool = True

    @property
    def content(self) -> bytes:
        return RECEIPT + sha256(self.name.encode()).digest()[:8]


def _one(name: str, details: dict[str, Any]) -> Case:
    return Case(name, details, [_purchase(details)])


def _goods_and_services() -> Case:
    return _one(
        "goods_and_services",
        _fiscal(
            2,
            items=[
                {"id": "1", "description": "Cemento gris", "total": "600.00", "kind": "good", "itbis_rate": "18"},
                {"id": "2", "description": "Instalación", "total": "402.00", "kind": "service", "itbis_rate": "18"},
            ],
            receipt_kind="mixed",
        ),
    )


def _several_purchases() -> Case:
    details = _fiscal(4, ncf=None, rnc=None, itbis=None, subtotal=None, total="900.00")
    return Case(
        "several_purchases",
        details,
        [
            _purchase(details, amount="400.00", row=1),
            _purchase(details, amount="500.00", row=2, merchant=SUPPLIERS[11]),
        ],
    )


def _bare(index: int) -> dict[str, Any]:
    return {**_fiscal(index, rnc=None, ncf=None, itbis=None, subtotal=None), "total": None}


#: In upload order. The repeat states the first purchase again.
CASES: tuple[Case, ...] = (
    _one("purchase_with_itbis", _fiscal(1)),
    _goods_and_services(),
    _one("credit_note", _fiscal(3, ncf="B0400000003", rnc=own_supplier(1))),
    _several_purchases(),
    _one("usd_purchase", _fiscal(5, currency="USD")),
    _one("no_comprobante", _fiscal(6, ncf=None)),
    _one("repeat", _fiscal(1)),
    Case("unreadable_read", _bare(8), [], readable=False),
    Case("read_for_review", _bare(9), [], complete=False),
)


def upload(rig, person, case: Case):  # noqa: ANN001, ANN201
    """One receipt through the product upload, read as the case says."""

    rig.stub.reads[sha256(case.content).hexdigest()] = (case.details, case.rows)
    rig.stub.readable, rig.stub.complete = case.readable, case.complete
    return _upload(_as(rig, person), case.content)
