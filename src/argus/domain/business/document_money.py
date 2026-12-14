"""What one document is worth to the Business, and the totals of a set of them.

Inicio's month figures and Registros' cards count here and differ only in the
documents they pass. A rule about a document's money has this one owner.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Literal

from argus.domain.business.fiscal_identity import kept_off_606
from argus.domain.business.reporting import FiscalAmount, FiscalTotal, summarize_fiscal

Family = Literal["sale", "purchase"]
Effect = Literal["known", "unknown", "unsupported"]
Amount = Literal["total", "net", "itbis"]
Basis = Literal["net_amount", "itbis"]
KIND: dict[Family | None, str] = {
    "sale": "income",
    "purchase": "expense",
    None: "unknown",
}


@dataclass(frozen=True)
class DocumentMoney:
    """One document's money as it prints, in minor units of ``currency``."""

    family: Family | None
    currency: str | None
    #: The NCF or e-CF as saved.
    number: str | None
    sin_comprobante: bool
    #: A credit note subtracts from its family's totals.
    credit: bool
    total_minor: int | None
    #: Before ITBIS: the net after discount, or a sale's declared Monto Facturado.
    net_minor: int | None
    itbis_minor: int | None
    #: Whether the record's money can be counted at all.
    effect: Effect = "known"
    #: The amounts the record states but no total can count: ``unsupported``
    #: in more digits than the currency holds, ``unknown`` with no currency.
    uncounted: Mapping[Amount, Effect] = field(default_factory=dict)


def off_the_files(
    family: Family | None, number: str | None, sin_comprobante: bool
) -> bool:
    """A document no 606 or 607 line carries that still counts for the Business:
    one marked sin comprobante, or a purchase on a comprobante the 606 never
    lists (``kept_off_606``)."""

    return sin_comprobante or (family == "purchase" and kept_off_606(number))


def off_the_606(document: DocumentMoney) -> bool:
    """A purchase whose ITBIS the 606 cannot credit."""

    return document.family == "purchase" and off_the_files(
        document.family, document.number, document.sin_comprobante
    )


def purchase_cost(document: DocumentMoney) -> int | None:
    """What a purchase costs the Business before creditable ITBIS. ITBIS off the
    606 cannot be credited, so a purchase off it costs its whole total."""

    return document.total_minor if off_the_606(document) else document.net_minor


def creditable_itbis(document: DocumentMoney) -> int | None:
    """The ITBIS a purchase lets the Business credit: none off the 606."""

    return 0 if off_the_606(document) else document.itbis_minor


def before_itbis(document: DocumentMoney) -> int | None:
    """A sale's income or a purchase's cost before ITBIS, unsigned."""

    if document.family == "purchase":
        return purchase_cost(document)
    return document.net_minor


def itbis(document: DocumentMoney) -> int | None:
    """A sale's ITBIS charged or a purchase's creditable ITBIS, unsigned."""

    if document.family == "purchase":
        return creditable_itbis(document)
    return document.itbis_minor


def sign(document: DocumentMoney) -> Literal[-1, 1]:
    """A credit note subtracts from its family's totals."""

    return -1 if document.credit else 1


def signed_before_itbis(document: DocumentMoney) -> int | None:
    """``before_itbis`` as a total counts it."""

    amount = before_itbis(document)
    return None if amount is None else sign(document) * amount


def _amount(document: DocumentMoney, basis: Basis) -> FiscalAmount:
    off = off_the_606(document)
    if basis == "itbis":
        minor, source = itbis(document), None if off else "itbis"
    else:
        minor, source = before_itbis(document), "total" if off else "net"
    effect, stated = document.effect, minor is not None
    if source in document.uncounted:
        effect, minor, stated = document.uncounted[source], None, True
    elif minor is None or document.currency is None or document.family is None:
        effect = "unknown"
    return FiscalAmount(
        currency=document.currency,
        kind=KIND[document.family],
        basis=basis,
        amount_minor=minor,
        populated=stated,
        effect=effect,
        sign=sign(document),
    )


def money_totals(
    documents: Iterable[DocumentMoney], basis: Basis
) -> dict[tuple[str | None, str], FiscalTotal]:
    """One basis's total by currency and family kind: before ITBIS
    (``net_amount``) or ``itbis``. A credit note subtracts. An amount that is
    missing or cannot be counted adds nothing and leaves its total incomplete."""

    totals = summarize_fiscal(_amount(document, basis) for document in documents)
    return {(total.currency, total.kind): total for total in totals}
