"""The one calculation of a draft and of the invoice that is sent. Tax is rounded
once per rate."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal

from argus.domain.business.contracts.dgii import to_cents
from argus.domain.business.contracts.invoicing import (
    InvoiceAmounts,
    InvoiceDraft,
    InvoiceItem,
)

#: The e-CF code of each rate and treatment a line can state.
INDICATORS = {
    (Decimal(18), "taxable"): 1,
    (Decimal(16), "taxable"): 2,
    (Decimal(0), "taxable"): 3,
    (Decimal(0), "exempt"): 4,
}
EXEMPT = 4


@dataclass(frozen=True)
class CalculatedLine:
    quantity: str
    unit_price: str
    subtotal: str
    discount: str
    net: str
    rate: str
    tax: str
    indicator: int


@dataclass(frozen=True)
class TaxBucket:
    indicator: int
    rate: str
    base: str
    tax: str


@dataclass(frozen=True)
class InvoiceCalculation:
    lines: tuple[CalculatedLine, ...]
    buckets: tuple[TaxBucket, ...]
    taxable: str
    exempt: str
    amounts: InvoiceAmounts


def decimal_input(value: str) -> Decimal | None:
    text = value.strip().replace(",", ".")
    if not re.fullmatch(r"\d{1,7}(?:\.\d{1,2})?", text):
        return None
    return Decimal(text)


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
        or quantity <= 0
        or quantity > 1000
        or tax > 100
    ):
        return None
    subtotal = to_cents(quantity * price)
    return (subtotal, discount) if discount <= subtotal else None


def indicator(item: InvoiceItem) -> int | None:
    return INDICATORS.get((decimal_input(item.tax), item.tax_treatment))


def rate_tax(base: Decimal, rate: Decimal) -> Decimal:
    return to_cents(base * rate / 100)


def invoice_amounts(data: InvoiceDraft) -> InvoiceAmounts | None:
    """The totals of a draft, also while a line has a rate or treatment that
    cannot be sent. None while a line has no amount."""

    if not data.items or data.tax_inclusion != "excluded":
        return None
    bases: dict[Decimal, Decimal] = {}
    discounts = Decimal(0)
    for item in data.items:
        line = line_base(item)
        if line is None:
            return None
        subtotal, discount = line
        rate = decimal_input(item.tax)
        bases[rate] = bases.get(rate, Decimal(0)) + subtotal - discount
        discounts += discount
    net = sum(bases.values(), Decimal(0))
    tax = sum((rate_tax(base, rate) for rate, base in bases.items()), Decimal(0))
    return InvoiceAmounts(
        subtotal=money(net + discounts),
        discount=money(discounts),
        tax=money(tax),
        total=money(net + tax),
    )


def calculate_invoice(data: InvoiceDraft) -> InvoiceCalculation | None:
    """None while a line has no amount, or a rate or treatment that cannot be sent."""

    amounts = invoice_amounts(data)
    if amounts is None:
        return None
    lines: list[CalculatedLine] = []
    bases: dict[tuple[int, Decimal], Decimal] = {}
    for item in data.items:
        code = indicator(item)
        if code is None:
            return None
        subtotal, discount = line_base(item)
        rate = decimal_input(item.tax)
        net = subtotal - discount
        before = bases.get((code, rate), Decimal(0))
        bases[code, rate] = before + net
        lines.append(
            CalculatedLine(
                quantity=format(decimal_input(item.quantity), "f"),
                unit_price=money(decimal_input(item.price)),
                subtotal=money(subtotal),
                discount=money(discount),
                net=money(net),
                rate=str(int(rate)),
                # The lines of one rate add up to the tax on their whole base.
                tax=money(rate_tax(before + net, rate) - rate_tax(before, rate)),
                indicator=code,
            )
        )
    buckets = tuple(
        TaxBucket(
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
