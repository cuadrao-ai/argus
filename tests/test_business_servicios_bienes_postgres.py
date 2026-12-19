"""On real local Postgres: Servicios or Bienes comes from what was bought.
The reader's kind of the receipt suggests the side, the last side a person
typed for the supplier wins over it, a mixed receipt splits by its lines, and
with no source the side is missing. No model reads the lines (#2690)."""

from uuid import uuid4

import pytest
from argus.domain.business.contracts.actions import ReviewDraft
from argus.domain.business.contracts.dgii import FiscalReview, PurchaseReview
from argus.domain.business.contracts.facts import BusinessFactPatch, MontosReview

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

    draft, shown = links._fresh(service, context, 3, items=[LABOR, PARTS], receipt_kind="mixed")
    assert shown.declaration_suggestions.amount_side.model_dump() == {
        "value": "mixed", "source": "reading",
    }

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


def test_a_mixed_read_with_one_unlabeled_line_leaves_the_side_to_the_person(actions):  # noqa: ANN001
    service, context = actions
    links._remembered(service, context, category="09", payment_method="01")

    draft, shown = links._fresh(
        service, context, 4, items=[LABOR, {**PARTS, "kind": None}], receipt_kind="mixed"
    )

    assert shown.facts.lines.state == "unknown"
    assert _sides(shown) == {
        "services_amount": (None, "net_amount", True),
        "goods_amount": (None, "net_amount", True),
    }
    approved = fiscal.approve(service, context, draft, shown.version)
    assert approved.outcome == "applied", approved
    recorded = service.dossier(context, draft)
    assert (recorded.dgii.services_amount, recorded.dgii.goods_amount) == (None, None)
    assert "billed_amount_zero" in recorded.missing


def _accepted(service, context, number: int, **printed):  # noqa: ANN001, ANN003, ANN202
    """A receipt read with ``printed`` and accepted as the dossier showed it."""

    draft, shown = links._fresh(service, context, number, **printed)
    approved = fiscal.approve(service, context, draft, shown.version)
    assert approved.outcome == "applied", approved
    return draft, shown, service.dossier(context, draft)


@pytest.mark.parametrize(
    ("kind", "expected"),
    [("goods", (None, "1000.00")), ("services", ("1000.00", None))],
    ids=["a supermarket or fuel receipt", "a phone bill"],
)
@pytest.mark.parametrize("category", ["02", "09"])
def test_the_kind_read_picks_the_side_under_any_tipo_de_gasto(actions, kind, expected, category):  # noqa: ANN001
    service, context = actions
    links._remembered(service, context, category=category, payment_method="01")

    draft, shown, recorded = _accepted(service, context, 5, receipt_kind=kind)

    assert shown.declaration_suggestions.amount_side.model_dump() == {"value": kind, "source": "reading"}
    assert (shown.dgii.services_amount, shown.dgii.goods_amount) == expected
    # Showing it saved nothing; the approval saves the amounts and no source for them.
    assert fiscal.revisions(service, draft)[-2]["dgii"] is None
    assert (recorded.dgii.services_amount, recorded.dgii.goods_amount) == expected
    assert "amount_side" not in recorded.dgii.suggestion_sources
    assert "billed_amount_zero" not in recorded.missing
    assert not {"services_amount", "goods_amount"} & set(_overrides(service, draft))
    # The approval's revision starts from what the review showed: no side changed in it.
    approval = recorded.history[-1]
    assert (approval.before_dgii.services_amount, approval.before_dgii.goods_amount) == expected


@pytest.mark.parametrize("printed", [{"receipt_kind": "unknown"}, {}], ids=["unknown kind", "a read with no kind"])
def test_with_no_kind_the_side_is_missing_until_a_person_types_it(actions, printed):  # noqa: ANN001
    service, context = actions
    links._remembered(service, context, category="02", payment_method="01")

    draft, shown, recorded = _accepted(service, context, 6, **printed)

    assert shown.declaration_suggestions.amount_side is None
    assert (shown.dgii.services_amount, shown.dgii.goods_amount) == (None, None)
    assert (recorded.dgii.services_amount, recorded.dgii.goods_amount) == (None, None)
    assert "billed_amount_zero" in recorded.missing

    typed = _review(service, context, draft, purchase=PurchaseReview(goods_amount="1000.00"))
    assert (typed.dgii.services_amount, typed.dgii.goods_amount) == ("0.00", "1000.00")
    assert "billed_amount_zero" not in typed.missing
    assert typed.history[-1].reviewed_declaration_fields == ("goods_amount",)
    assert typed.history[-1].inherited_declaration_fields == ("services_amount",)


def _overrides(service, draft) -> list[str]:  # noqa: ANN001
    with service.authority.pool.connection() as db:
        [held] = db.execute(
            "select resolution->'business'->'fiscal_overrides'"
            " from public.financial_import_events where id=%s",
            (draft,),
        ).fetchone()
    return held or []


def test_the_last_side_a_person_typed_for_the_supplier_wins_over_the_reading(actions):  # noqa: ANN001
    service, context = actions
    # A first receipt read as services, where the person typed Bienes instead.
    first, shown = links._fresh(service, context, 7, receipt_kind="services")
    assert shown.declaration_suggestions.amount_side.source == "reading"
    typed = _review(service, context, first, purchase=PurchaseReview(goods_amount="1000.00"))
    assert (typed.dgii.services_amount, typed.dgii.goods_amount) == ("0.00", "1000.00")
    assert _overrides(service, first) == ["goods_amount"]

    _, later = links._fresh(service, context, 8, receipt_kind="services")

    assert later.declaration_suggestions.amount_side.model_dump() == {
        "value": "goods", "source": "last_choice",
    }
    assert (later.dgii.services_amount, later.dgii.goods_amount) == (None, "1000.00")


@pytest.mark.parametrize("state", ["open", "accepted"])
def test_a_side_cuadrao_gave_is_never_a_last_choice(actions, state):  # noqa: ANN001
    """A side that followed the reading, on an open draft or saved by an
    approval, is not a person's choice: the next receipt reads its own kind."""

    service, context = actions
    if state == "accepted":
        _accepted(service, context, 9, receipt_kind="goods")
    else:
        links._fresh(service, context, 9, receipt_kind="goods")

    _, later = links._fresh(service, context, 10, receipt_kind="services")

    assert later.declaration_suggestions.amount_side.model_dump() == {
        "value": "services", "source": "reading",
    }
    assert (later.dgii.services_amount, later.dgii.goods_amount) == ("1000.00", None)


def test_a_typed_split_and_the_rest_of_the_net_are_no_last_choice(actions):  # noqa: ANN001
    service, context = actions
    first, _ = links._fresh(service, context, 11, receipt_kind="goods")
    split = _review(service, context, first, purchase=PurchaseReview(services_amount="200.00"))
    assert (split.dgii.services_amount, split.dgii.goods_amount) == ("200.00", "800.00")

    _, later = links._fresh(service, context, 12, receipt_kind="goods")

    assert later.declaration_suggestions.amount_side.source == "reading"


def test_an_accepted_record_keeps_its_saved_amounts_and_follows_its_own_side(actions):  # noqa: ANN001
    """A record accepted with the whole net in Servicios, as the Tipo de gasto
    rule left it, keeps that amount whatever a later reading or choice says,
    and a corrected total moves on the side it saved."""

    service, context = actions
    draft, _ = links._fresh(service, context, 13)
    _review(service, context, draft, purchase=PurchaseReview(category="02", payment_method="01"))
    approved = fiscal.approve(service, context, draft, service.dossier(context, draft).version)
    assert approved.outcome == "applied", approved
    # What the old rule saved at the approval for Tipo 02: Servicios linked,
    # typed by nobody.
    with service.authority.pool.connection() as db, db.transaction():
        db.execute(
            "update public.financial_import_events set resolution=jsonb_set("
            "resolution,'{business,dgii,services_amount}','\"1000.00\"') where id=%s",
            (draft,),
        )
    before = service.dossier(context, draft)
    assert (before.dgii.services_amount, before.dgii.goods_amount) == ("1000.00", None)

    # A later receipt of the supplier with a typed Bienes changes nothing here.
    other, _ = links._fresh(service, context, 14, receipt_kind="goods")
    _review(service, context, other, purchase=PurchaseReview(goods_amount="1000.00"))
    after = service.dossier(context, draft)
    assert after.dgii == before.dgii
    assert after.history == before.history

    corrected = _review(
        service, context, draft,
        facts=BusinessFactPatch.model_validate({"amount": {"state": "known", "value": "1298.00"}}),
        dgii=FiscalReview.model_validate({
            "fiscal": {"rnc": fiscal.SUPPLIER, "ncf": "B0100000413", "itbis": "198.00"},
            "declaration": after.dgii.model_dump(mode="json"),
        }),
    )
    assert (corrected.dgii.services_amount, corrected.dgii.goods_amount) == ("1100.00", None)
