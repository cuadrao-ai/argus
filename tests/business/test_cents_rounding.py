import ast
from decimal import ROUND_DOWN, Decimal, localcontext
from pathlib import Path

import pytest
from argus.domain.business.contracts.invoicing import (
    InvoiceAmounts,
    InvoiceDraft,
    InvoiceItem,
)
from argus.domain.business.dgii_606_rules import itbis_limit
from argus.domain.business.invoicing.calculation import invoice_amounts

BUSINESS = Path(__file__).resolve().parents[2] / "src/argus/domain/business"


@pytest.mark.parametrize(
    ("base", "ceiling", "tax", "total"),
    [
        ("100.25", "18.59", "18.05", "118.30"),
        ("100.75", "18.69", "18.14", "118.89"),
    ],
)
def test_half_cent_itbis_rounds_even_for_the_606_ceiling_and_up_on_invoices(
    base: str, ceiling: str, tax: str, total: str
) -> None:
    item = InvoiceItem(id="line", quantity="1", price=base, tax="18")
    draft = InvoiceDraft(items=(item,), tax_inclusion="excluded")
    with localcontext() as context:
        context.rounding = ROUND_DOWN
        assert itbis_limit(Decimal(base)) == Decimal(ceiling)
        assert invoice_amounts(draft) == InvoiceAmounts(
            subtotal=base, discount="0.00", tax=tax, total=total
        )


def _cent_quantizers(tree: ast.Module) -> list[int]:
    """Only skip proven non-cent scales, such as bank scores and statement amounts."""
    constants = {
        target.id: node.value
        for node in tree.body
        if isinstance(node, ast.Assign)
        for target in node.targets
        if isinstance(target, ast.Name)
    }
    lines = []
    for call in ast.walk(tree):
        if not (
            isinstance(call, ast.Call)
            and isinstance(call.func, ast.Attribute)
            and call.func.attr == "quantize"
        ):
            continue
        unit = call.args[0] if call.args else None
        if isinstance(unit, ast.Name):
            unit = constants.get(unit.id)
        match unit:
            case ast.Call(
                func=ast.Name(id="Decimal"), args=[ast.Constant(value=str(text))]
            ):
                if Decimal(text).as_tuple().exponent != -2:
                    continue
        lines.append(call.lineno)
    return sorted(lines)


def test_only_to_cents_quantizes_business_money_to_cents() -> None:
    violations = {}
    owner = BUSINESS / "contracts/dgii.py"
    assert owner.is_file()
    for path in sorted(BUSINESS.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        if path == owner:
            tree.body = [
                node
                for node in tree.body
                if not (isinstance(node, ast.FunctionDef) and node.name == "to_cents")
            ]
        if lines := _cent_quantizers(tree):
            violations[str(path.relative_to(BUSINESS))] = lines
    assert violations == {}, "Use to_cents for cents rounding"


def test_guard_checks_named_inline_and_computed_units() -> None:
    source = """
UNIT = Decimal("1E-2")
SCORE = Decimal("0.001")
amount.quantize(UNIT)
amount.quantize(Decimal("1.00"))
amount.quantize(Decimal(1).scaleb(-digits))
score.quantize(SCORE)
amount.quantize(Decimal("0.0001"))
"""
    assert _cent_quantizers(ast.parse(source)) == [4, 5, 6]
