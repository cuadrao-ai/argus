"""The totals and tax of an invoice that is sent. Tax is rounded once per rate."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from argus.domain.business.contracts.invoicing import (
    InvoiceAmounts,
    InvoiceDraft,
    InvoiceItem,
)

from .validation import decimal_input, line_amounts, money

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


def indicator(item: InvoiceItem) -> int | None:
    return INDICATORS.get((decimal_input(item.tax), item.tax_treatment))


def _tax(base: Decimal, rate: Decimal) -> Decimal:
    return Decimal(money(base * rate / 100))


def calculate_invoice(data: InvoiceDraft) -> InvoiceCalculation | None:
    """None while a line has no amount, or a rate or treatment that cannot be sent."""

    if not data.items or data.tax_inclusion != "excluded":
        return None
    lines: list[CalculatedLine] = []
    bases: dict[tuple[int, Decimal], Decimal] = {}
    for item in data.items:
        line, code = line_amounts(item), indicator(item)
        if line is None or code is None:
            return None
        rate = decimal_input(item.tax)
        net = Decimal(line.subtotal) - Decimal(line.discount)
        before = bases.get((code, rate), Decimal(0))
        bases[code, rate] = before + net
        lines.append(
            CalculatedLine(
                quantity=format(decimal_input(item.quantity), "f"),
                unit_price=money(decimal_input(item.price)),
                subtotal=line.subtotal,
                discount=line.discount,
                net=money(net),
                rate=str(int(rate)),
                # The lines of one rate add up to the tax on their whole base.
                tax=money(_tax(before + net, rate) - _tax(before, rate)),
                indicator=code,
            )
        )
    buckets = tuple(
        TaxBucket(
            indicator=code,
            rate=str(int(rate)),
            base=money(base),
            tax=money(_tax(base, rate)),
        )
        for (code, rate), base in sorted(bases.items())
    )
    net = sum(bases.values(), Decimal(0))
    tax = sum((Decimal(bucket.tax) for bucket in buckets), Decimal(0))
    discount = sum((Decimal(line.discount) for line in lines), Decimal(0))
    exempt = bases.get((EXEMPT, Decimal(0)), Decimal(0))
    return InvoiceCalculation(
        lines=tuple(lines),
        buckets=buckets,
        taxable=money(net - exempt),
        exempt=money(exempt),
        amounts=InvoiceAmounts(
            subtotal=money(net + discount),
            discount=money(discount),
            tax=money(tax),
            total=money(net + tax),
        ),
    )
