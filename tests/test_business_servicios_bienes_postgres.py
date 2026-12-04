"""On real local Postgres: a mixed receipt opens with Servicios and Bienes
split from its lines, a typed side leaves the rest of the net linked on the
other, and no model reads the lines (#2690)."""

from uuid import uuid4

from argus.domain.business.contracts.actions import ReviewDraft
from argus.domain.business.contracts.dgii import PurchaseReview
from argus.domain.business.contracts.facts import MontosReview

from tests import test_business_approval_fiscal_postgres as fiscal
from tests import test_business_fiscal_links_postgres as links

users = fiscal.users
shared_actions = fiscal.shared_actions
actions = fiscal.actions
pytestmark = fiscal.pytestmark

LABOR = {"id": "1", "description": "Mano de obra", "total": "300.00", "kind": "service", "itbis_rate": "18"}
PARTS = {"id": "2", "description": "Pastillas de freno", "total": "700.00", "kind": "good", "itbis_rate": "18"}


def _sides(shown) -> dict:  # noqa: ANN001
    """Servicios and Bienes as the dossier shows them: amount, source, linked."""

    return {
        side: (getattr(shown.dgii, side), shown.inheritance[side].field, shown.inheritance[side].inherited)
        for side in ("services_amount", "goods_amount")
    }


def _review(service, context, draft, **change):  # noqa: ANN001, ANN003, ANN202
    version = service.dossier(context, draft).version
    result = service.review(context, draft, ReviewDraft(version=version, **change), str(uuid4()))
    assert result.outcome == "applied", result
    return service.dossier(context, draft)


def test_a_mixed_read_opens_split_from_its_lines_and_a_typed_side_leaves_the_rest(actions):  # noqa: ANN001
    service, context = actions
    links._remembered(service, context, category="09", payment_method="01")

    draft, shown = links._fresh(service, context, 3, items=[LABOR, PARTS])

    assert [(line.kind, line.amount) for line in shown.facts.lines.value] == [
        ("service", "300"), ("good", "700"),
    ]
    assert "lines" not in shown.model_facing()["facts"]
    assert _sides(shown) == {
        "services_amount": ("300.00", "receipt_lines", True),
        "goods_amount": ("700.00", "receipt_lines", True),
    }
    assert shown.dgii_calculated.billed_amount == "1000.00"

    typed = _review(
        service, context, draft,
        purchase=PurchaseReview(category="09", payment_method="01", services_amount="200.00"),
    )
    assert _sides(typed) == {
        "services_amount": ("200.00", "receipt_lines", False),
        "goods_amount": ("800.00", "net_amount_remainder", True),
    }
    assert typed.dgii_calculated.billed_amount == "1000.00"

    restored = _review(
        service, context, draft,
        montos=MontosReview(restore_inherited=("services_amount", "goods_amount")),
    )
    assert _sides(restored) == _sides(shown)

    approved = fiscal.approve(service, context, draft, restored.version)
    assert approved.outcome == "applied", approved
    saved = service.dossier(context, draft).dgii
    assert (saved.services_amount, saved.goods_amount) == ("300.00", "700.00")


def test_a_read_with_one_unlabeled_line_keeps_the_tipo_de_gasto_rule(actions):  # noqa: ANN001
    service, context = actions
    links._remembered(service, context, category="09", payment_method="01")

    _, shown = links._fresh(service, context, 4, items=[LABOR, {**PARTS, "kind": None}])

    assert shown.facts.lines.state == "unknown"
    assert _sides(shown) == {
        "services_amount": (None, "net_amount", True),
        "goods_amount": ("1000.00", "net_amount", True),
    }
