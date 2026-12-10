"""Price and ITBIS for an issued document. Round tax once per taxable base."""

from __future__ import annotations

import re
from collections.abc import Mapping
from decimal import ROUND_HALF_UP, Decimal

from argus.domain.business.contracts.invoicing import (
    CalculatedLine,
    InvoiceAmounts,
    InvoiceCalculation,
    InvoiceDraft,
    InvoiceItem,
    TaxBucket,
)

_CENT = Decimal("0.01")
# DGII e-CF, DetallesItems/IndicadorFacturacion; 4 is exempt, not zero-rated.
_TAX = {
    Decimal(18): (1, "taxable"),
    Decimal(16): (2, "taxable"),
    Decimal(0): (4, "exempt"),
}


def decimal_input(value: str) -> Decimal | None:
    text = value.strip().replace(",", ".")
    return Decimal(text) if re.fullmatch(r"[0-9]{1,7}(?:\.[0-9]{1,2})?", text) else None


def _round(value: Decimal) -> Decimal:
    return value.quantize(_CENT, rounding=ROUND_HALF_UP)


def _itbis(base: Decimal, rate: Decimal) -> Decimal:
    return _round(base * rate / 100)


def calculate_line(
    item: InvoiceItem, *, preceding_bases: Mapping[Decimal, Decimal] | None = None
) -> tuple[CalculatedLine | None, dict[str, str]]:
    values = {
        k: decimal_input(getattr(item, k) or ("0" if k == "discount" else ""))
        for k in ("quantity", "price", "discount", "tax")
    }
    errors = {key: "decimal" for key, value in values.items() if value is None}
    qty, price, discount, rate = (
        values[k] for k in ("quantity", "price", "discount", "tax")
    )
    if qty is not None and not 0 < qty <= 1000:
        errors["quantity"] = "quantity"
    if rate is not None and rate not in _TAX:
        errors["tax"] = "unsupported_tax_rate"
    if item.tax_treatment is None:
        errors["tax_treatment"] = "required"
    elif rate in _TAX and item.tax_treatment != _TAX[rate][1]:
        errors["tax_treatment"] = (
            "exempt_requires_zero"
            if item.tax_treatment == "exempt"
            else "unsupported_tax_rate"
        )
    if errors:
        return None, errors
    assert (
        qty is not None
        and price is not None
        and discount is not None
        and rate is not None
    )
    subtotal = _round(qty * price)
    if discount > subtotal:
        return None, {"discount": "amount"}
    net = subtotal - discount
    prior = preceding_bases.get(rate, Decimal(0)) if preceding_bases else Decimal(0)
    # Printing allocates the change in rounded tax since the last line of this rate.
    # These differences telescope to the tax on the full base, including ties.
    display_tax = _itbis(prior + net, rate) - _itbis(prior, rate)
    return CalculatedLine(
        id=item.id,
        quantity=format(qty, "f"),
        unit_price=format(price, ".2f"),
        discount=format(discount, ".2f"),
        subtotal=format(subtotal, ".2f"),
        net=format(net, ".2f"),
        tax=format(display_tax, ".2f"),
        indicator=_TAX[rate][0],
        rate=str(int(rate)),
        unit_measure=item.unit_measure,
    ), {}


def calculate_invoice(data: InvoiceDraft) -> InvoiceCalculation | None:
    if not data.items or data.tax_inclusion != "excluded":
        return None
    lines = []
    bases: dict[Decimal, Decimal] = {}
    for item in data.items:
        line, _ = calculate_line(item, preceding_bases=bases)
        if line is None:
            return None
        lines.append(line)
        rate = Decimal(line.rate)
        bases[rate] = bases.get(rate, Decimal(0)) + Decimal(line.net)
    buckets = tuple(
        TaxBucket(
            indicator=_TAX[rate][0],
            rate=str(int(rate)),
            base=format(base, ".2f"),
            tax=format(_itbis(base, rate), ".2f"),
        )
        for rate, base in sorted(bases.items(), reverse=True)
    )
    tax = sum((Decimal(b.tax) for b in buckets), Decimal(0))
    net = sum(bases.values(), Decimal(0))
    exempt = bases.get(Decimal(0), Decimal(0))
    discount = sum(Decimal(line.discount) for line in lines)
    return InvoiceCalculation(
        lines=tuple(lines),
        tax_buckets=buckets,
        taxable_subtotal=format(net - exempt, ".2f"),
        exempt_subtotal=format(exempt, ".2f"),
        amounts=InvoiceAmounts(
            subtotal=format(net + discount, ".2f"),
            discount=format(discount, ".2f"),
            tax=format(tax, ".2f"),
            total=format(net + tax, ".2f"),
        ),
    )
