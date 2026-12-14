"""Over HTTP, on the real app, Auth and Postgres: a purchase typed with no paper
before typing one was retired still reads sin comprobante, a person approves it
and it is recorded, and it never reaches the 606, while a new typed purchase or
sale is refused; the tipo de gasto a person chose for an RNC comes back as a
suggestion in that Business only and is stored only when a person keeps it; a
sale's payment split is written after approval and after an export."""

from __future__ import annotations

from uuid import uuid4

import pytest
from argus.domain.business.contracts.actions import CaptureNote, ReviewDraft
from argus.domain.business.contracts.facts import BusinessFactPatch
from psycopg import Connection
from psycopg.types.json import Jsonb

from tests import test_business_actions_postgres as business
from tests import test_business_fiscal_routes_postgres as routes
from tests import test_financial_accounts_postgres as shared
from tests.business_accept_support import accept
from tests.test_business_approve_unpaid_postgres import (
    BUYER_OR_SUPPLIER,
    SIDE,
    SPAN,
    _approve,
    _block,
    _declaration,
    _declare,
    _export,
    _fiscal_profile,
    _get,
    _month,
    _recorded,
    _reviewed,
)
from tests.test_business_fiscal_routes_postgres import _known, _post, _review
from tests.test_business_scope_switch_routes_postgres import (
    API,
    _as,
    web,
)
from tests.test_business_scope_switch_routes_postgres import (
    pytestmark as _local_supabase,
)

actions = business.actions
users = business.users
world = routes.world
people = web
pytestmark = _local_supabase
TEXT = "Gasolina en la estación"
PURCHASE = {"amount": "500.00", "occurred_on": "2026-09-03"}
OTHER_SUPPLIER = "199990048"


@pytest.fixture(autouse=True)
def _typed_notes(typed_notes_on: None) -> None:
    """These flows start a draft by typing a note: typed notes on."""


def _typed(world) -> dict:  # noqa: ANN001
    """A purchase in the shape the retired typed-purchase path left: a note's
    draft holding only the typed facts, sin comprobante, under a capture
    receipt whose stored command still carries ``purchase``."""

    note = _post(world, "/business/captures", {"text": TEXT}, world.alice.headers)
    assert note.status_code == 200, note.text
    draft = note.json()["draft_id"]
    typed = _review(
        world,
        draft,
        {
            "version": note.json()["version"],
            "facts": _known(
                {
                    "kind": "expense",
                    "amount": PURCHASE["amount"],
                    "occurred_on": PURCHASE["occurred_on"],
                    "counterparty": TEXT,
                    "receipt_state": "no_receipt",
                }
            ),
        },
        world.alice.headers,
    )
    assert typed.status_code == 200, typed.text
    with Connection.connect(shared.DSN) as db:
        db.execute("set local session_replication_role=replica")
        stored = db.execute(
            "update public.business_action_receipts"
            " set command=jsonb_set(command,'{request,purchase}',%s)"
            " where command->>'action'='capture_note' and outcome->>'draft_id'=%s",
            (Jsonb(PURCHASE), draft),
        )
        assert stored.rowcount == 1
    return typed.json()


def _money_rows(world) -> int:  # noqa: ANN001
    with Connection.connect(shared.DSN) as db:
        return db.execute(
            "select count(*) from public.financial_records where user_id=%s",
            (world.alice.id,),
        ).fetchone()[0]


def test_a_typed_purchase_still_reads_what_the_person_typed_and_nothing_else(world) -> None:  # noqa: ANN001
    dossier = _dossier(world, _typed(world)["draft_id"])

    facts = dossier["facts"]
    assert {
        name: facts[name]["value"]
        for name in ("kind", "amount", "occurred_on", "counterparty", "receipt_state")
    } == {
        "kind": "expense",
        "amount": "500",
        "occurred_on": "2026-09-03",
        "counterparty": TEXT,
        "receipt_state": "no_receipt",
    }
    assert facts["fiscal"] is None
    assert dossier["dgii"] is None
    assert dossier["sin_comprobante"] is True
    assert dossier["blockers"] == []
    assert dossier["accounts"] == []
    assert dossier["approval_action"] == "record_expense"
    assert _money_rows(world) == 0


def test_a_person_reviews_it_alone_and_the_bandeja_holds_it_until_then(world) -> None:  # noqa: ANN001
    dossier = _typed(world)
    draft = dossier["draft_id"]

    assert [
        item["draft_id"]
        for item in _get(world, "/business/captures", view="inbox").json()["items"]
    ] == [draft]
    assert _get(world, "/business/overview", **SPAN).json()["bandeja_attention_count"] == 1
    many = _post(
        world,
        "/business/drafts/approve-listos",
        {"items": [{"draft_id": draft, "version": dossier["version"]}]},
        world.alice.headers,
    )
    assert many.status_code == 200, many.text
    assert [item["code"] for item in many.json()["results"]] == ["not_listo"]
    assert _money_rows(world) == 0

    assert _approve(world, draft, dossier["version"], "expense").status_code == 200
    assert _money_rows(world) == 1
    assert _get(world, "/business/captures", view="inbox").json()["items"] == []


def test_an_approved_typed_purchase_is_recorded_and_stays_out_of_the_606(world) -> None:  # noqa: ANN001
    _fiscal_profile(world)
    declared, _ = _recorded(
        world,
        "expense",
        "B0100000041",
        id_type="1",
        category="02",
        services_amount="1000.00",
        payment_method="01",
    )
    dossier = _typed(world)
    recorded = _approve(world, dossier["draft_id"], dossier["version"], "expense")
    assert recorded.status_code == 200, recorded.text

    expenses = _get(world, "/business/expenses", **SPAN).json()["items"]
    assert TEXT in [item["merchant"] for item in expenses]
    month = _month(world)
    assert month["dgii_forms"]["606"] == "prepared_candidate"
    assert month["closed"] is True
    assert (month["missing_rnc"], month["missing_ncf"]) == ([], [])
    assert month["missing_payment_form"] == []
    block = _block(month)
    # Registros gives a record with no document no amount before ITBIS, and
    # the month counts the same: only the declared 1000.00 purchase.
    assert block["expense_before_itbis_minor"] == 100000
    report = {
        item["counterparty"]: item
        for item in world.client.post(
            f"{API}/business/reports/query", json={}, headers=world.alice.headers
        ).json()["items"]
    }
    assert report[TEXT]["fiscal_classification"] == "no_comprobante"

    manifest, rows, forms = _export(world)
    assert TEXT in [row["Proveedor"] for row in rows]
    assert forms["606"] == "prepared_candidate"
    assert manifest["dgii"]["forms"]["606"]["record_count"] == 1
    typed = next(
        item
        for item in manifest["dgii"]["reconciliation"]
        if item["draft_id"] == dossier["draft_id"]
    )
    assert (typed["disposition"], typed["reason"]) == ("excluded", "no_fiscal_number")
    assert declared in [item["draft_id"] for item in manifest["dgii"]["reconciliation"]]


@pytest.mark.parametrize(
    "typed",
    [{"purchase": PURCHASE}, {"document_type": "venta"}, {"document_type": "recibo"}],
    ids=["purchase", "sale", "named_receipt"],
)
def test_a_new_typed_purchase_or_sale_is_refused_and_leaves_nothing(
    world,  # noqa: ANN001
    typed: dict,
) -> None:
    answer = _post(
        world, "/business/captures", {"text": TEXT, **typed}, world.alice.headers
    )

    assert answer.status_code == 422, answer.text
    assert answer.json()["code"] == "validation_error"
    assert _get(world, "/business/captures").json()["items"] == []


def _purchase(  # noqa: ANN202
    world,  # noqa: ANN001
    person,  # noqa: ANN001
    ncf: str,
    rnc: str = BUYER_OR_SUPPLIER,
    grant=None,  # noqa: ANN001
    **declared,
):
    """A reviewed purchase with this supplier and comprobante."""

    note = _post(world, "/business/captures", {"text": ncf}, _as(person, grant))
    assert note.status_code == 200, note.text
    answer = _review(
        world,
        note.json()["draft_id"],
        {
            "version": note.json()["version"],
            "facts": _known(
                {
                    "kind": "expense",
                    "amount": "1180.00",
                    "currency": "DOP",
                    "occurred_on": "2026-09-03",
                    "counterparty": "Ferretería Prueba",
                }
            ),
            "dgii": {
                "fiscal": {"rnc": rnc, "ncf": ncf, "itbis": "180.00"},
                "declaration": _declaration("expense", **declared),
            },
        },
        _as(person, grant),
    )
    assert answer.status_code == 200, answer.text
    return answer.json()


def _suggested_type(dossier: dict) -> str | None:
    """The tipo de gasto the dossier offers, which only a last choice gives."""

    offered = dossier["declaration_suggestions"]["category"]
    assert offered is None or offered["source"] == "last_choice"
    return offered and offered["value"]


def _chosen(world, ncf: str, category: str, rnc: str = BUYER_OR_SUPPLIER) -> dict:  # noqa: ANN001
    """A purchase approved with the type a person chose."""

    dossier = _purchase(world, world.alice, ncf, rnc, category=category)
    answer = _approve(world, dossier["draft_id"], dossier["version"], "expense")
    assert answer.status_code == 200, answer.text
    return answer.json()


def test_the_type_a_person_chose_for_an_rnc_comes_back_as_a_suggestion(world) -> None:  # noqa: ANN001
    assert _suggested_type(_purchase(world, world.alice, "B0100000051")) is None
    _chosen(world, "B0100000052", "02")

    dashed = f"{BUYER_OR_SUPPLIER[:3]}-{BUYER_OR_SUPPLIER[3:8]}-{BUYER_OR_SUPPLIER[8:]}"
    fresh = _purchase(world, world.alice, "B0100000053", dashed)
    assert _suggested_type(fresh) == "02"
    assert fresh["dgii"]["category"] is None
    assert (
        _suggested_type(_purchase(world, world.alice, "B0100000054", OTHER_SUPPLIER))
        is None
    )


def _approve_shown(world, dossier: dict, suggestions: dict):  # noqa: ANN001, ANN202
    """The approve request the review screen sends: the suggestions it showed."""

    return accept(
        world.client,
        f"{API}/business/drafts/{dossier['draft_id']}/approve",
        json={
            "version": dossier["version"],
            "action": "record_expense",
            "suggestions": suggestions,
        },
        headers={**world.alice.headers, "Idempotency-Key": str(uuid4())},
    )


def test_an_approval_saves_the_suggestion_it_was_shown(world) -> None:  # noqa: ANN001
    _fiscal_profile(world)
    earlier = _chosen(world, "B0100000061", "02")
    _declare(world, earlier["draft_id"], payment_method="01", **SIDE)
    dossier = _purchase(world, world.alice, "B0100000062", payment_method="01")
    assert _suggested_type(dossier) == "02"
    assert dossier["declaration_suggestions"]["amount_side"] == {
        "value": "services",
        "source": "last_choice",
    }

    answer = _approve_shown(world, dossier, dossier["declaration_suggestions"])

    assert answer.status_code == 200, answer.text
    recorded = answer.json()
    assert recorded["dgii"]["category"] == "02"
    assert recorded["dgii"]["category_suggested"] is False
    assert recorded["dgii"]["suggestion_sources"] == {"category": "last_choice"}
    assert recorded["declaration_suggestions"] == {
        "amount_side": None,
        "category": None,
        "payment_method": None,
    }
    rows = {row["NCF"]: row for row in _export(world)[1]}
    assert rows["B0100000062"]["Tipo de gasto"].startswith("02")
    assert _month(world)["dgii_forms"]["606"] == "prepared_candidate"

    changed = _declare(world, dossier["draft_id"], category="05")
    assert changed["dgii"]["category"] == "05"
    assert "suggestion_sources" not in changed["dgii"]


def test_an_approval_without_the_suggestion_leaves_the_answer_blank(world) -> None:  # noqa: ANN001
    _fiscal_profile(world)
    _chosen(world, "B0100000063", "02")
    dossier = _purchase(world, world.alice, "B0100000064", payment_method="01")
    assert _suggested_type(dossier) == "02"

    answer = _approve(world, dossier["draft_id"], dossier["version"], "expense")

    assert answer.status_code == 200, answer.text
    recorded = answer.json()
    assert recorded["dgii"]["category"] is None
    assert recorded["declaration_suggestions"]["category"] is None
    rows = {row["NCF"]: row for row in _export(world)[1]}
    assert rows["B0100000064"]["Tipo de gasto"] == ""
    assert _month(world)["dgii_forms"]["606"] == "needs_review"


@pytest.mark.parametrize(
    "shown",
    [
        {"category": {"value": "12", "source": "last_choice"}},
        {"category": {"value": "02", "source": "guess"}},
    ],
)
def test_an_approval_refuses_an_invalid_suggestion(world, shown: dict) -> None:  # noqa: ANN001
    dossier = _purchase(world, world.alice, "B0100000065")

    answer = _approve_shown(world, dossier, shown)

    assert answer.status_code == 422, answer.text
    assert _purchase_state(world, dossier["draft_id"]) == ("open", None)


def test_an_approval_refuses_a_suggestion_for_an_answer_the_draft_has(world) -> None:  # noqa: ANN001
    _chosen(world, "B0100000066", "02")
    dossier = _purchase(world, world.alice, "B0100000067", category="03")

    answer = _approve_shown(
        world, dossier, {"category": {"value": "02", "source": "last_choice"}}
    )

    assert answer.status_code == 422, answer.text
    assert answer.json()["code"] == "suggestion_stale"
    assert _purchase_state(world, dossier["draft_id"]) == ("open", "03")


def _purchase_state(world, draft: str) -> tuple:  # noqa: ANN001
    dossier = world.client.get(
        f"{API}/business/drafts/{draft}/dossier", headers=world.alice.headers
    ).json()
    return dossier["review_state"], (dossier["dgii"] or {}).get("category")


def test_a_type_nobody_confirmed_is_no_choice(world) -> None:  # noqa: ANN001
    dossier = _purchase(
        world, world.alice, "B0100000071", category="02", category_suggested=True
    )
    assert _approve(world, dossier["draft_id"], dossier["version"], "expense").is_success
    assert _suggested_type(_purchase(world, world.alice, "B0100000072")) is None


def test_a_draft_with_its_own_choice_or_a_sale_shows_no_suggestion(world) -> None:  # noqa: ANN001
    _chosen(world, "B0100000081", "02")

    own = _purchase(world, world.alice, "B0100000082", category="03")
    assert _suggested_type(own) is None
    _, sale = _reviewed(world, "income", "B0100000083")
    assert _suggested_type(sale) is None


def test_the_last_choice_wins_and_an_unrelated_edit_moves_nothing(world) -> None:  # noqa: ANN001
    first = _chosen(world, "B0100000091", "02")
    _chosen(world, "B0100000092", "03")
    assert _suggested_type(_purchase(world, world.alice, "B0100000093")) == "03"

    _declare(world, first["draft_id"], paid_on="2026-09-10")
    assert _suggested_type(_purchase(world, world.alice, "B0100000094")) == "03"
    _declare(world, first["draft_id"], category="07")
    assert _suggested_type(_purchase(world, world.alice, "B0100000095")) == "07"


def test_a_suggestion_never_crosses_businesses(people) -> None:  # noqa: ANN001
    alice = people.alice
    dossier = _purchase(people, alice, "B0100000101", category="02")
    assert _approve(people, dossier["draft_id"], dossier["version"], "expense").is_success
    assert _suggested_type(_purchase(people, alice, "B0100000102")) == "02"

    assert _suggested_type(_purchase(people, people.bob, "B0100000103")) is None
    assert (
        _suggested_type(
            _purchase(people, people.bob, "B0100000104", grant=people.grant_c)
        )
        is None
    )


def _split(world, draft: str, version: int, headers=None, **split):  # noqa: ANN001, ANN003, ANN202
    return _review(
        world,
        draft,
        {"version": version, "payment_split": split},
        headers or world.alice.headers,
    )


def _sale(world, ncf: str = "B0100000111") -> tuple[str, dict]:  # noqa: ANN001
    return _recorded(
        world, "income", ncf, id_type="1", income_type="1", billed_amount="1000.00"
    )


def _dossier(world, draft: str) -> dict:  # noqa: ANN001
    return _get(world, f"/business/drafts/{draft}/dossier").json()


def test_a_split_written_after_approval_ships_the_607_and_stays_open_after_export(
    world,
) -> None:  # noqa: ANN001
    _fiscal_profile(world)
    draft, _ = _sale(world)
    before = _dossier(world, draft)
    assert before["review_state"] == "accepted"
    assert before["payment_split_editable"] is True
    assert before["declaration_editable"] is False
    assert _month(world)["dgii_forms"]["607"] == "needs_review"
    money = _money_rows(world)

    answer = _split(world, draft, before["version"], cash="1180.00")

    assert answer.status_code == 200, answer.text
    after = answer.json()
    assert after["dgii"]["cash"] == "1180.00"
    assert [
        after["dgii"][name]
        for name in ("bank", "card", "credit", "gift", "barter", "other_payment")
    ] == [None] * 6
    assert after["dgii"]["income_type"] == "1"
    assert after["dgii"]["billed_amount"] == "1000.00"
    assert after["version"] == before["version"] + 1
    assert after["facts"] == before["facts"]
    assert _money_rows(world) == money
    assert _month(world)["dgii_forms"]["607"] == "prepared_candidate"

    assert _export(world)[2]["607"] == "prepared_candidate"
    exported = _dossier(world, draft)
    assert exported["dgii"]["cash"] == "1180.00"
    assert exported["payment_split_editable"] is True
    assert _suggested_type(exported) is None
    edited = _split(world, draft, exported["version"], cash="1000.00", card="180.00")
    assert edited.status_code == 200, edited.text
    saved = _dossier(world, draft)["dgii"]
    assert (saved["cash"], saved["card"]) == ("1000.00", "180.00")


def test_each_write_changes_only_the_buckets_it_names(world) -> None:  # noqa: ANN001
    _fiscal_profile(world)
    draft, _ = _sale(world, "B0100000112")
    version = _dossier(world, draft)["version"]

    first = _split(world, draft, version, cash="1000.00").json()
    assert _month(world)["dgii_forms"]["607"] == "needs_review"
    second = _split(world, draft, first["version"], credit="180.00").json()
    assert (second["dgii"]["cash"], second["dgii"]["credit"]) == ("1000.00", "180.00")
    assert _month(world)["dgii_forms"]["607"] == "prepared_candidate"
    third = _split(world, draft, second["version"], credit=None).json()
    assert (third["dgii"]["cash"], third["dgii"]["credit"]) == ("1000.00", None)


def test_a_sale_with_no_declaration_gets_the_split_and_nothing_else(world) -> None:  # noqa: ANN001
    note = _post(world, "/business/captures", {"text": "venta"}, world.alice.headers)
    draft = note.json()["draft_id"]
    reviewed = _review(
        world,
        draft,
        {
            "version": note.json()["version"],
            "facts": _known(
                {
                    "kind": "income",
                    "amount": "1180.00",
                    "currency": "DOP",
                    "occurred_on": "2026-09-03",
                }
            ),
        },
        world.alice.headers,
    ).json()
    assert _approve(world, draft, reviewed["version"], "income").is_success
    before = _dossier(world, draft)
    assert before["review_state"] == "accepted"
    assert before["dgii"]["form"] == "607"
    assert before["dgii"]["billed_amount"] == "1180.00"
    assert before["inheritance"]["billed_amount"]["inherited"] is True

    answer = _split(world, draft, before["version"], bank="1180.00")

    assert answer.status_code == 200, answer.text
    declared = answer.json()["dgii"]
    assert declared["form"] == "607"
    assert declared["bank"] == "1180.00"
    assert {
        name: value
        for name, value in declared.items()
        if name not in {"form", "bank"} and value is not None
    } == {"billed_amount": "1180.00"}
    assert _month(world)["dgii_forms"]["607"] != "prepared_candidate"
    assert _export(world)[2]["607"] == "no_aplica"
    assert (
        len(
            world.client.post(
                f"{API}/business/reports/query", json={}, headers=world.alice.headers
            ).json()["items"]
        )
        == 1
    )


def test_an_approved_sale_can_change_a_fact_and_its_split_together(world) -> None:  # noqa: ANN001
    draft, _ = _sale(world, "B0100000117")
    before = _dossier(world, draft)

    corrected = _review(
        world,
        draft,
        {
            "version": before["version"],
            "payment_split": {"cash": "1180.00"},
            "facts": _known({"counterparty": "Otro"}),
        },
        world.alice.headers,
    )

    assert corrected.status_code == 200, corrected.text
    after = _dossier(world, draft)
    assert after["review_state"] == "accepted"
    assert after["approval_result"] == before["approval_result"]
    assert after["facts"]["counterparty"]["value"] == "Otro"
    assert after["dgii"]["cash"] == "1180.00"


def test_a_purchase_takes_no_split(world) -> None:  # noqa: ANN001
    draft, _ = _recorded(world, "expense", "B0100000114")
    before = _dossier(world, draft)
    assert before["payment_split_editable"] is False

    refused = _split(world, draft, before["version"], cash="1180.00")

    assert refused.status_code == 422, refused.text
    assert refused.json()["code"] == "fiscal_direction_unsupported"
    assert _dossier(world, draft)["version"] == before["version"]


def test_a_purchase_with_no_declaration_takes_no_split_either(world) -> None:  # noqa: ANN001
    dossier = _typed(world)
    assert dossier["payment_split_editable"] is False

    refused = _split(world, dossier["draft_id"], dossier["version"], cash="500.00")

    assert refused.status_code == 422, refused.text
    assert refused.json()["code"] == "fiscal_direction_unsupported"
    assert _dossier(world, dossier["draft_id"])["dgii"] is None


def test_an_open_sale_takes_the_split_on_the_same_route(world) -> None:  # noqa: ANN001
    draft, dossier = _reviewed(world, "income", "B0100000115")
    assert dossier["payment_split_editable"] is True

    answer = _split(world, draft, dossier["version"], cash="1180.00")

    assert answer.status_code == 200, answer.text
    assert answer.json()["review_state"] == "open"
    assert answer.json()["dgii"]["cash"] == "1180.00"
    recorded = _approve(world, draft, answer.json()["version"], "income")
    assert recorded.status_code == 200, recorded.text
    assert recorded.json()["dgii"]["cash"] == "1180.00"


def test_someone_who_prepares_writes_the_split_and_a_stale_write_is_refused(
    world,
) -> None:  # noqa: ANN001
    draft, before = _reviewed(world, "income", "B0100000116")
    version = before["version"]
    accountant = _as(world.bob, world.grant)

    written = _split(world, draft, version, accountant, cash="1180.00")
    assert written.status_code == 200, written.text
    stale = _split(world, draft, version, cash="1000.00")
    assert stale.status_code == 409, stale.text

    approved = _approve(world, draft, written.json()["version"], "income")
    assert approved.status_code == 200, approved.text
    refused = _split(world, draft, approved.json()["version"], accountant, cash="1000.00")
    assert (refused.status_code, refused.json()["code"]) == (
        403,
        "business_permission_denied",
    )
    assert _dossier(world, draft)["dgii"]["cash"] == "1180.00"


def test_the_model_reads_neither_the_suggestion_nor_the_split(actions) -> None:  # noqa: ANN001
    from argus.domain.business.contracts.dgii import SalePaymentSplit

    service, context, _ = actions
    note = service.capture(context, CaptureNote(text="venta"), str(uuid4()))
    facts = BusinessFactPatch.model_validate(_known({"kind": "income"}))
    typed = service.review(
        context,
        note.draft_id,
        ReviewDraft(version=note.version, facts=facts),
        str(uuid4()),
    )
    assert typed.outcome == "applied", typed
    split = service.review(
        context,
        note.draft_id,
        ReviewDraft(version=typed.version, payment_split=SalePaymentSplit(cash="100.00")),
        str(uuid4()),
    )
    assert split.outcome == "applied", split

    dossier = service.dossier(context, note.draft_id)
    assert dossier.payment_split_editable is True
    view = dossier.model_facing()
    assert not {"declaration_suggestions", "payment_split_editable"} & set(view)
    assert all(
        "payment_split" not in source.get("text", "") for source in view["sources"]
    )
    assert any(source["kind"] == "web_action" for source in view["sources"])
