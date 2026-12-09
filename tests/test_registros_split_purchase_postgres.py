"""On real local Postgres: Registros lists a purchase accepted with Servicios
and Bienes both filled, with one side, and with neither. The row names what
each side follows, in the words the contract allows (#2690)."""

import json
import os
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import cuadrao_shared
import pytest
from argus.api.business import require_business_person, require_business_surface
from argus.api.business_drafts import DraftContext, require_drafts
from argus.api.business_reports import router as reports_router
from argus.api.routers.business_drafts import router as drafts_router
from argus.domain.business.contracts.actions import ReviewDraft
from argus.domain.business.contracts.dgii import PurchaseReview
from argus.domain.business.spaces import PostgresSpaceStore
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests import test_business_approval_fiscal_postgres as fiscal
from tests import test_business_fiscal_links_postgres as links

users = fiscal.users
shared_actions = fiscal.shared_actions
actions = fiscal.actions
pytestmark = fiscal.pytestmark

LABOR = {"id": "1", "description": "Mano de obra", "total": "300.00", "kind": "service", "itbis_rate": "18"}
PARTS = {"id": "2", "description": "Pastillas de freno", "total": "700.00", "kind": "good", "itbis_rate": "18"}
SIDES = ("services_amount", "goods_amount")
#: The answers of this test's routes as the web tests read them. Record again
#: with CUADRAO_RECORD_SPLIT_FIXTURE=1 when a route states something new.
RECORDED = Path(cuadrao_shared.__file__).parent / "registros_split_purchases.json"


@pytest.fixture
def registros(actions):  # noqa: ANN001, ANN201
    service, context = actions
    app = FastAPI()
    app.include_router(reports_router, prefix="/business")
    app.include_router(drafts_router)

    @app.middleware("http")
    async def identify(request, call_next):  # noqa: ANN001, ANN202
        request.state.request_id = "synthetic-registros-split"
        return await call_next(request)

    app.dependency_overrides[require_business_surface] = lambda: None
    app.dependency_overrides[require_drafts] = lambda: DraftContext(
        service, context.actor.actor_id, str(context.actor.space_id), context.grant_id
    )
    app.dependency_overrides[require_business_person] = lambda: SimpleNamespace(
        spaces=PostgresSpaceStore(service.authority.pool)
    )
    with TestClient(app) as http:
        yield http


def _stated(answers: dict) -> dict:
    """What the answers state of each purchase's sides, free of ids and names."""

    return {
        "rows": sorted(
            (
                {name: row[name] for name in (*SIDES, "inheritance", "missing", "stage", "net_amount", "attachment_count")}
                for row in answers["query"]["items"]
            ),
            key=lambda row: [row[side] or "" for side in SIDES],
        ),
        "fiscal_totals": answers["query"]["fiscal_totals"],
        "amounts_preview": answers["amounts_preview"],
    }


def _typed(service, context, draft, **purchase) -> None:  # noqa: ANN001, ANN003
    version = service.dossier(context, draft).version
    result = service.review(
        context, draft, ReviewDraft(version=version, purchase=PurchaseReview(**purchase)), str(uuid4())
    )
    assert result.outcome == "applied", result


def _accept(service, context, draft) -> None:  # noqa: ANN001
    approved = fiscal.approve(service, context, draft, service.dossier(context, draft).version)
    assert approved.outcome == "applied", approved


def test_registros_lists_purchases_accepted_with_both_sides_one_side_and_neither(actions, registros):  # noqa: ANN001
    service, context = actions

    # A taller receipt split by its lines, where the person typed Servicios
    # three times and left it at the lines' own amount.
    both, _ = links._fresh(service, context, 2, items=[LABOR, PARTS], receipt_kind="mixed")
    for amount in ("350.00", "1000.00", "300.00"):
        _typed(service, context, both, services_amount=amount)
    _accept(service, context, both)
    one, _ = links._fresh(service, context, 3, receipt_kind="goods")
    _accept(service, context, one)
    report = {"schema_version": 2, "filters": {"record_families": ["purchase"]}}
    # Both purchases add up to their net, so the goods-only one is a known
    # zero of Servicios (#2714).
    whole = registros.post("/business/reports/query", json=report).json()["fiscal_totals"]
    assert {
        total["basis"]: (total["amount"], total["complete"], total["populated_count"])
        for total in whole
    } == {
        "goods": ("1700.00", True, 2),
        "services": ("300.00", True, 1),
        "itbis": ("360.00", True, 2),
    }
    # A purchase with neither side has no known split: both totals turn partial.
    blank, _ = links._fresh(service, context, 4)
    _accept(service, context, blank)

    answers = {
        "query": registros.post("/business/reports/query", json=report),
        **{
            f"dossier_{name}": registros.get(f"/business/drafts/{draft}/dossier")
            for name, draft in (("both", both), ("one", one), ("blank", blank))
        },
        "amounts_preview": registros.post(
            f"/business/drafts/{both}/amounts-preview",
            json={"version": service.dossier(context, both).version},
        ),
    }

    assert {name: answer.status_code for name, answer in answers.items()} == dict.fromkeys(answers, 200)
    answer = answers["query"].json()
    rows = {row["draft_id"]: row for row in answer["items"]}
    shown = {
        name: {
            side: (rows[draft][side], rows[draft]["inheritance"][side]["field"], rows[draft]["inheritance"][side]["inherited"])
            for side in SIDES
        }
        for name, draft in (("both", str(both)), ("one", str(one)), ("blank", str(blank)))
    }
    assert shown == {
        "both": {
            "services_amount": ("300.00", "receipt_lines", False),
            "goods_amount": ("700.00", "net_amount_remainder", True),
        },
        "one": {
            "services_amount": (None, "net_amount", True),
            "goods_amount": ("1000.00", "net_amount", True),
        },
        "blank": {
            "services_amount": (None, "net_amount", True),
            "goods_amount": (None, "net_amount", True),
        },
    }
    # The dossier and the unsaved-form preview name the same links as the row.
    for name in ("dossier_both", "amounts_preview"):
        links_shown = answers[name].json()["inheritance"]
        assert {side: links_shown[side]["field"] for side in SIDES} == {
            side: shown["both"][side][1] for side in SIDES
        }
    assert {
        total["basis"]: (total["known_amount"], total["complete"], total["unknown_count"])
        for total in answer["fiscal_totals"]
    } == {
        "goods": ("1700.00", False, 1),
        "services": ("300.00", False, 1),
        "itbis": ("540.00", True, 0),
    }
    recorded = {name: answers[name].json() for name in ("query", "amounts_preview")}
    if os.getenv("CUADRAO_RECORD_SPLIT_FIXTURE"):
        RECORDED.write_text(json.dumps(recorded, indent=1, ensure_ascii=False) + "\n")
    # The web tests parse this recorded answer: it states what the route states.
    assert _stated(json.loads(RECORDED.read_text())) == _stated(recorded)
