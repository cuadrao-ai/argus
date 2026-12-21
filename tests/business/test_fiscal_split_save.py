"""A review keeps one typed 606 side. Montos can move the net past it."""

from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

import pytest
from argus.api.app_setup import http_exception_handler
from argus.api.business_drafts import require_drafts
from argus.api.dependencies import request_id_middleware
from argus.api.routers.business_drafts import router
from argus.domain.business.actions import BusinessActions
from argus.domain.business.actions.amounts_preview import preview_amounts
from argus.domain.business.amount_inheritance import inherit_amounts
from argus.domain.business.contracts.amounts import AmountsPreviewRequest
from argus.domain.business.contracts.facts import BusinessResolution
from argus.domain.business.dgii_export import line_values
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from tests.business.test_history_review_intent import projected
from tests.business.test_missing_reasons import judged
from tests.business.test_review_no_change import review_command  # noqa: F401
from tests.dgii import test_606_rule_table as table


def saved(tx) -> BusinessResolution:
    return BusinessResolution.model_validate(tx.imports.put_event.call_args.args[0].resolution["business"])


def fiscal_body(resolution, side, value):
    fiscal = resolution.facts.fiscal
    return {
        "dgii": {
            "fiscal": {"rnc": fiscal.rnc.value, "ncf": fiscal.ncf.value, "itbis": fiscal.itbis.value},
            "declaration": {**resolution.dgii.model_dump(mode="json"), side: value},
        },
        "montos": {"override_inherited": [side]},
    }


def split(event, resolution, overrides):
    current = resolution.model_copy(update={
        "dgii": resolution.dgii.model_copy(update={"services_amount": "400.00", "goods_amount": "600.00"}),
        "fiscal_overrides": overrides,
        "amount_derived": False,
    })
    event.resolution["business"] = current.model_dump(mode="json")
    return current


@pytest.mark.parametrize("side,other", [("goods_amount", "services_amount"), ("services_amount", "goods_amount")])
@pytest.mark.parametrize("legacy", [False, True])
@pytest.mark.parametrize("editor", ["purchase", "fiscal", "snapshot"])
def test_last_side_wins_and_the_other_follows_the_net(review_command, side, other, legacy, editor):  # noqa: F811
    review, tx, event, resolution = review_command
    previous = (other, side, "itbis") if legacy else (other, "itbis")
    current = split(event, resolution, previous)
    body = fiscal_body(current, side, "250.00")
    if editor == "purchase":
        body = {"purchase": {side: "250.00"}}
    elif editor == "snapshot":
        del body["montos"]

    assert review(body).outcome == "applied"
    result = saved(tx)
    assert result.fiscal_overrides == tuple(sorted((side, "itbis")))
    assert getattr(result.dgii, side) == "250.00"
    assert getattr(result.dgii, other) == "750.00"
    assert result.facts.net_amount == current.facts.net_amount
    [change] = projected(tx, event).history
    assert change.reviewed_declaration_fields == (side,)
    assert change.inherited_declaration_fields == (other,)
    assert change.reason is None


def test_retyping_the_linked_value_changes_which_side_follows_on_preview_and_save(review_command):  # noqa: F811
    review, tx, event, resolution = review_command
    current = split(event, resolution, ("services_amount",))
    preview = preview_amounts(current, AmountsPreviewRequest(
        version=event.version, declaration=current.dgii, override_inherited=("goods_amount",),
    ))
    assert preview.inheritance["services_amount"].field == "net_amount_remainder"
    assert preview.inheritance["services_amount"].inherited
    assert preview.inheritance["services_amount"].value == "400.00"
    assert review(fiscal_body(current, "goods_amount", "600.00")).outcome == "applied"
    assert saved(tx).fiscal_overrides == ("goods_amount",)
    assert projected(tx, event).history[0].inherited_declaration_fields == ()


def review_route(tx, event, body):
    service = BusinessActions(None, SimpleNamespace(money=SimpleNamespace(accounts=object())))
    service.dossier = lambda *_: projected(tx, event)
    app = FastAPI()

    app.middleware("http")(request_id_middleware)
    app.add_exception_handler(HTTPException, http_exception_handler)
    app.include_router(router)
    app.dependency_overrides[require_drafts] = lambda: SimpleNamespace(for_draft=lambda _: tx.context, service=service)
    with TestClient(app) as client:
        return client.patch(
            f"/business/drafts/{event.id}/review",
            json={"version": event.version, **body},
            headers={"Idempotency-Key": str(uuid4())},
        )


@pytest.mark.parametrize("side", ["services_amount", "goods_amount"])
@pytest.mark.parametrize("editor", ["purchase", "fiscal", "snapshot"])
def test_review_route_refuses_even_a_cent_over_the_discounted_net(review_command, side, editor):  # noqa: F811
    _, tx, event, resolution = review_command
    facts = event.resolution["business"]["facts"]
    facts["discount"] = {**facts["net_amount"], "value": "100"}
    body = fiscal_body(resolution, side, "900.01")
    if editor == "purchase":
        body = {"purchase": {side: "900.01"}}
    elif editor == "snapshot":
        del body["montos"]
    response = review_route(tx, event, body)
    assert response.status_code == 422
    assert response.json()["code"] == "fiscal_split_over_net"
    assert "no-store" in response.headers["cache-control"]
    tx.imports.put_event.assert_not_called()
    assert not any("insert into public.business_draft_revisions" in call.args[0] for call in tx.rows.call_args_list)


@pytest.mark.parametrize("goods,remaining", [("250.00", "750.00"), ("1000.00", "0.00")])
def test_review_route_saves_the_typed_side_and_returns_its_linked_remainder(review_command, goods, remaining):  # noqa: F811
    _, tx, event, resolution = review_command
    current = split(event, resolution, ("services_amount",))
    response = review_route(tx, event, fiscal_body(current, "goods_amount", goods))
    assert response.status_code == 200
    [revision] = response.json()["history"]
    assert revision["after_dgii"]["goods_amount"] == goods
    assert revision["after_dgii"]["services_amount"] == remaining
    assert revision["reviewed_declaration_fields"] == ["goods_amount"]
    assert revision["inherited_declaration_fields"] == ["services_amount"]
    assert saved(tx).fiscal_overrides == ("goods_amount",)


@pytest.mark.parametrize("editor", ["purchase", "snapshot"])
def test_an_unmarked_pair_uses_606_order_and_names_the_adjusted_side(review_command, editor):  # noqa: F811
    _, tx, event, resolution = review_command
    current = split(event, resolution, ("services_amount", "goods_amount"))
    values = {"services_amount": "100.00", "goods_amount": "200.00"}
    body = {"purchase": values}
    if editor == "snapshot":
        body = fiscal_body(current, "goods_amount", values["goods_amount"])
        del body["montos"]
        body["dgii"]["declaration"].update(values)
    response = review_route(tx, event, body)
    assert response.status_code == 200
    [revision] = response.json()["history"]
    assert saved(tx).fiscal_overrides == ("goods_amount",)
    assert revision["after_dgii"]["services_amount"] == "800.00"
    assert revision["reviewed_declaration_fields"] == ["goods_amount"]
    assert revision["inherited_declaration_fields"] == ["services_amount"]


@pytest.mark.parametrize("editor", ["purchase", "snapshot"])
@pytest.mark.parametrize("blank", [None, "0.00"])
def test_a_blank_peer_cannot_mask_an_overrun_in_a_full_split(review_command, editor, blank):  # noqa: F811
    _, tx, event, resolution = review_command
    amounts = {"services_amount": "1100.00", "goods_amount": blank}
    body = {"purchase": amounts}
    if editor == "snapshot":
        body = fiscal_body(resolution, "services_amount", amounts["services_amount"])
        del body["montos"]
        body["dgii"]["declaration"].update(amounts)
    response = review_route(tx, event, body)
    assert response.status_code == 422
    assert response.json()["code"] == "fiscal_split_over_net"
    tx.imports.put_event.assert_not_called()


@pytest.mark.parametrize("net,remaining,goods_cell", [
    ("850.00", "450.00", "450.00"),
    ("400.00", "0.00", ""),
    ("399.99", None, None),
])
def test_montos_can_lower_the_net_and_only_an_overrun_holds_the_606(review_command, net, remaining, goods_cell):  # noqa: F811
    review, tx, event, resolution = review_command
    record = table.record(itbis="0.00")
    resolution = resolution.model_copy(update={
        "facts": record.facts.model_copy(update={"net_amount": resolution.facts.net_amount}),
        "dgii": record.declaration,
    })
    split(event, resolution, ("services_amount",))
    amount = {"state": "known", "value": net}
    assert review({"facts": {"amount": amount}, "montos": {"net_amount": amount}}).outcome == "applied"
    result = saved(tx)
    assert (result.dgii.services_amount, result.dgii.goods_amount) == ("400.00", remaining)
    assert result.fiscal_overrides == ("services_amount",)
    view = projected(tx, event)
    [change] = view.history
    assert change.reviewed_declaration_fields == ()
    assert change.inherited_declaration_fields == ("goods_amount",)
    assert "inherited_declaration_fields" not in view.model_facing()["history"][0]
    subject = replace(
        record, amount=result.facts.amount.value, facts=result.facts,
        declaration=result.dgii, fiscal_overrides=result.fiscal_overrides,
    )
    row = judged((subject,))
    if goods_cell is None:
        assert (row.ready, row.missing, row.missing_fields) == (False, ("fiscal_split_over_net",), ("net_amount",))
        assert row.reasons["fiscal_split_over_net"].field == "billed_amount"
        assert row.reasons["fiscal_split_over_net"].words == "business.transactions.layout.workflow.missing.fiscal_split_over_net"
    else:
        assert (row.ready, row.missing) == (True, ())
        assert line_values(subject)[7:10] == ("400.00", goods_cell, net)


@pytest.mark.parametrize("side,expected", [
    ("services_amount", ("400.00", "600.00")),
    ("goods_amount", ("800.00", "200.00")),
])
def test_saving_either_side_clears_a_legacy_shortfall(review_command, side, expected):  # noqa: F811
    _, tx, event, _ = review_command
    record = table.legacy_split("200.00")
    current = BusinessResolution(
        facts=record.facts,
        dgii=inherit_amounts(record.facts, record.declaration, record.fiscal_overrides),
        fiscal_overrides=record.fiscal_overrides,
    )
    event.resolution["business"] = current.model_dump(mode="json")
    row = judged((record,))
    assert (row.ready, row.missing, row.missing_fields) == (False, ("fiscal_split_under_net",), ("net_amount",))
    reason = row.reasons["fiscal_split_under_net"]
    assert reason.field == "billed_amount"
    assert reason.words == "business.dossier.confirm.placeholder.amounts_mismatch"

    response = review_route(tx, event, fiscal_body(current, side, getattr(current.dgii, side)))
    assert response.status_code == 200
    result = saved(tx)
    assert result.fiscal_overrides == (side,)
    assert (result.dgii.services_amount, result.dgii.goods_amount) == expected
    after = replace(record, facts=result.facts, declaration=result.dgii, fiscal_overrides=result.fiscal_overrides)
    corrected = judged((after,))
    assert (corrected.ready, corrected.missing, corrected.missing_fields) == (True, (), ())


@pytest.mark.parametrize("editor", ["purchase", "fiscal"])
def test_repeating_one_legacy_value_still_names_the_moved_remainder(review_command, editor):  # noqa: F811
    review, tx, event, resolution = review_command
    current = split(event, resolution, ("services_amount", "goods_amount"))
    event.resolution["business"]["dgii"]["goods_amount"] = "200.00"
    body = fiscal_body(current, "services_amount", "400.00")
    if editor == "purchase":
        body = {"purchase": {"services_amount": "400.00"}}
    assert review(body).outcome == "applied"
    result = saved(tx)
    assert result.fiscal_overrides == ("services_amount",)
    assert result.dgii.goods_amount == "600.00"
    [change] = projected(tx, event).history
    assert change.reviewed_declaration_fields == ()
    assert change.inherited_declaration_fields == ("goods_amount",)


def test_a_flagged_split_allows_an_unrelated_save_and_a_correction(review_command):  # noqa: F811
    review, tx, event, resolution = review_command
    split(event, resolution, ("services_amount",))
    for edit, services, goods in [
        ({"montos": {"net_amount": {"state": "known", "value": "300.00"}}}, "400.00", None),
        ({"purchase": {"category": "09"}}, "400.00", None),
        ({"purchase": {"goods_amount": "100.00"}}, "200.00", "100.00"),
        ({"purchase": {"services_amount": "150.00"}}, "150.00", "150.00"),
    ]:
        result = review({"version": event.version, **edit})
        assert result.outcome == "applied" and result.version == event.version + 1
        event = tx.imports.put_event.call_args.args[0]
        tx.imports.event.return_value = event
        current = saved(tx)
        assert (current.dgii.services_amount, current.dgii.goods_amount) == (services, goods)
        assert current.facts.net_amount.value == "300"
