"""The one calculation of a draft and of the invoice that is sent. Tax is rounded
once per rate."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal

from argus.domain.business.contracts.dgii import to_cents
from argus.domain.business.contracts.invoice_issuance import PrintTaxBucket
from argus.domain.business.contracts.invoicing import (
    InvoiceAmounts,
    InvoiceDraft,
    InvoiceDraftAmounts,
    InvoiceItem,
    InvoiceLineAmounts,
)

from .line_facts import DECIMALS, DEFAULT_UNIT, EXEMPT, MAX_QUANTITY, WHOLE_DIGITS

#: The e-CF code of each rate and treatment a line can state.
INDICATORS = {
    (Decimal(18), "taxable"): 1,
    (Decimal(16), "taxable"): 2,
    (Decimal(0), "taxable"): 3,
    (Decimal(0), "exempt"): EXEMPT,
}
_NUMBER = re.compile(rf"\d{{1,{WHOLE_DIGITS}}}(?:\.\d{{1,{DECIMALS}}})?")


@dataclass(frozen=True)
class PricedLine:
    """The exact amounts of one line. The taxes of the lines of one rate add up
    to the tax on their whole base."""

    id: str
    subtotal: Decimal
    discount: Decimal
    rate: Decimal
    tax: Decimal

    @property
    def net(self) -> Decimal:
        return self.subtotal - self.discount


@dataclass(frozen=True)
class CalculatedLine:
    quantity: str
    unit: int | None
    unit_price: str
    subtotal: str
    discount: str
    net: str
    rate: str
    tax: str
    indicator: int


@dataclass(frozen=True)
class InvoiceCalculation:
    lines: tuple[CalculatedLine, ...]
    buckets: tuple[PrintTaxBucket, ...]
    taxable: str
    exempt: str
    amounts: InvoiceAmounts


def decimal_input(value: str) -> Decimal | None:
    text = value.strip().replace(",", ".")
    return Decimal(text) if _NUMBER.fullmatch(text) else None


def quantity_fits(quantity: Decimal) -> bool:
    return 0 < quantity <= MAX_QUANTITY


def money(value: Decimal) -> str:
    return format(to_cents(value), ".2f")


def line_base(item: InvoiceItem) -> tuple[Decimal, Decimal] | None:
    """The subtotal and discount of a line, or None while it has no amount."""

    quantity, price, tax, discount = (
        decimal_input(value)
        for value in (item.quantity, item.price, item.tax, item.discount or "0")
    )
    if (
        quantity is None
        or price is None
        or tax is None
        or discount is None
        or not quantity_fits(quantity)
        or tax > 100
    ):
        return None
    subtotal = to_cents(quantity * price)
    return (subtotal, discount) if discount <= subtotal else None


def indicator(item: InvoiceItem) -> int | None:
    return INDICATORS.get((decimal_input(item.tax), item.tax_treatment))


def printed_unit(item: InvoiceItem) -> int | None:
    """The unit that prints and goes out. A service has none, whatever its draft holds."""

    if item.classification != "goods":
        return None
    return item.unit or DEFAULT_UNIT


def rate_tax(base: Decimal, rate: Decimal) -> Decimal:
    return to_cents(base * rate / 100)


def priced_lines(data: InvoiceDraft) -> list[PricedLine]:
    """The lines that have an amount."""

    if data.tax_inclusion != "excluded":
        return []
    lines: list[PricedLine] = []
    bases: dict[Decimal, Decimal] = {}
    taxes: dict[Decimal, Decimal] = {}
    for item in data.items:
        line = line_base(item)
        if line is None:
            continue
        subtotal, discount = line
        rate = decimal_input(item.tax)
        before = taxes.get(rate, Decimal(0))
        bases[rate] = bases.get(rate, Decimal(0)) + subtotal - discount
        taxes[rate] = rate_tax(bases[rate], rate)
        lines.append(PricedLine(item.id, subtotal, discount, rate, taxes[rate] - before))
    return lines


def _totals(data: InvoiceDraft, priced: list[PricedLine]) -> InvoiceAmounts | None:
    if not priced or len(priced) < len(data.items):
        return None
    discount = sum((line.discount for line in priced), Decimal(0))
    net = sum((line.net for line in priced), Decimal(0))
    tax = sum((line.tax for line in priced), Decimal(0))
    return InvoiceAmounts(
        subtotal=money(net + discount),
        discount=money(discount),
        tax=money(tax),
        total=money(net + tax),
    )


def invoice_amounts(data: InvoiceDraft) -> InvoiceAmounts | None:
    """The totals of a draft, also while a line has a rate or treatment that
    cannot be sent. None while a line has no amount."""

    return _totals(data, priced_lines(data))


def draft_amounts(data: InvoiceDraft) -> InvoiceDraftAmounts:
    """The totals of a draft, and the amounts of each line that has one."""

    priced = priced_lines(data)
    amounts = _totals(data, priced)
    sendable = _calculation(data, priced, amounts)
    return InvoiceDraftAmounts(
        amounts=amounts,
        line_amounts=tuple(
            InvoiceLineAmounts(
                id=line.id,
                net=money(line.net),
                tax=money(line.tax),
                total=money(line.net + line.tax),
            )
            for line in priced
        ),
        taxable=sendable.taxable if sendable else None,
        exempt=sendable.exempt if sendable else None,
        tax_buckets=sendable.buckets if sendable else (),
    )


def calculate_invoice(data: InvoiceDraft) -> InvoiceCalculation | None:
    """None while a line has no amount, or a rate or treatment that cannot be sent."""

    priced = priced_lines(data)
    return _calculation(data, priced, _totals(data, priced))


def _calculation(
    data: InvoiceDraft, priced: list[PricedLine], amounts: InvoiceAmounts | None
) -> InvoiceCalculation | None:
    if amounts is None:
        return None
    lines: list[CalculatedLine] = []
    bases: dict[tuple[int, Decimal], Decimal] = {}
    for item, line in zip(data.items, priced, strict=True):
        code = indicator(item)
        if code is None:
            return None
        bases[code, line.rate] = bases.get((code, line.rate), Decimal(0)) + line.net
        lines.append(
            CalculatedLine(
                quantity=format(decimal_input(item.quantity), "f"),
                unit=printed_unit(item),
                unit_price=money(decimal_input(item.price)),
                subtotal=money(line.subtotal),
                discount=money(line.discount),
                net=money(line.net),
                rate=str(int(line.rate)),
                tax=money(line.tax),
                indicator=code,
            )
        )
    buckets = tuple(
        PrintTaxBucket(
            indicator=code,
            rate=str(int(rate)),
            base=money(base),
            tax=money(rate_tax(base, rate)),
        )
        for (code, rate), base in sorted(bases.items())
    )
    net = sum(bases.values(), Decimal(0))
    exempt = bases.get((EXEMPT, Decimal(0)), Decimal(0))
    return InvoiceCalculation(
        lines=tuple(lines),
        buckets=buckets,
        taxable=money(net - exempt),
        exempt=money(exempt),
        amounts=amounts,
    )
