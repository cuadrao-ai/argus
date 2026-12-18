"""Over the actions service on Postgres: the services or goods amount the
suggested side worked out moves with every later change to what it was worked
out from, in either order, so the 606 line agrees with the total. The Tipo de
gasto moves nothing. An amount a person typed never moves, and a real conflict
still holds the line."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID, uuid4

import pytest
from argus.domain.business.contracts.actions import (
    CaptureNote,
    ExistingDraft,
    ReviewDraft,
)
from argus.domain.business.contracts.dgii import FiscalReview, PurchaseReview
from argus.domain.business.contracts.facts import BusinessFactPatch, MontosReview
from argus.domain.business.fiscal_profile import set_profile
from argus.domain.business.reporting_query import ReportRequest
from argus.domain.business.reporting_store import read_report

from tests import test_business_actions_postgres as shared
from tests import test_business_attachment_preparation_postgres as reading
from tests import test_business_declaration_after_approval_postgres as records
from tests import test_business_dgii_postgres as dgii
from tests.tax_id_support import business_rnc

users = shared.users
shared_actions = shared.actions
actions = dgii.actions
prepared = reading.prepared
pytestmark = [shared.pytestmark, pytest.mark.owner_acts]
CONFLICT = ("fiscal_invoice_total_conflict", "amount")


@dataclass(frozen=True)
class Draft:
    service: object
    context: object
    id: object

    @property
    def view(self):  # noqa: ANN201
        return self.service.dossier(self.context, self.id)

    def write(self, key: str | None = None, **review):  # noqa: ANN003, ANN201
        written = self.service.review(
            self.context,
            self.id,
            ReviewDraft(version=self.view.version, **review),
            key or str(uuid4()),
        )
        assert written.outcome == "applied", written
        return written

    def fact(self, name: str, state: str = "known", value: object = None) -> None:
        self.write(
            facts=BusinessFactPatch.model_validate(
                {name: {"state": state, "value": value}}
            )
        )

    def total(self, value: str) -> None:
        self.fact("amount", value=value)

    def itbis(self, value: str | None) -> None:
        """The ITBIS row: the stored declaration goes back as it stands."""

        view = self.view
        fiscal = view.facts.fiscal
        self.write(
            dgii=FiscalReview.model_validate(
                {
                    "fiscal": {
                        "rnc": fiscal.rnc.value,
                        "ncf": fiscal.ncf.value,
                        "itbis": value,
                    },
                    "declaration": view.dgii.model_dump(mode="json"),
                }
            )
        )

    def pick(self, category: str | None) -> None:
        self.write(purchase=PurchaseReview(category=category))

    def typed(self, **amounts: str | None) -> None:
        """Más datos fiscales: the whole declaration, a person's amounts on it."""

        view = self.view
        fiscal = view.facts.fiscal
        self.write(
            dgii=FiscalReview.model_validate(
                {
                    "fiscal": {
                        "rnc": fiscal.rnc.value,
                        "ncf": fiscal.ncf.value,
                        "itbis": fiscal.itbis.value,
                    },
                    "declaration": {**view.dgii.model_dump(mode="json"), **amounts},
                }
            )
        )

    def tip(self, value: str) -> None:
        self.write(montos=MontosReview(legal_tip={"state": "known", "value": value}))

    def settled(self, **written: str | None) -> None:
        self.write(purchase=PurchaseReview(**written))

    @property
    def split(self) -> tuple[str | None, str | None]:
        view = self.view
        return view.dgii.services_amount, view.dgii.goods_amount


def drafted(service, context, ncf="B0100000061", *, side: str | None = "goods", **money) -> Draft:  # noqa: ANN001, ANN003
    """A reviewed draft, 300.00 DOP and ITBIS 0.00 unless told otherwise, on a
    business account, with a blank declaration. ``side`` is the side a person
    last typed for its supplier on an earlier, still open receipt: the one
    source of a side a typed purchase has. None leaves it with no source."""

    set_profile(service.authority, context, dgii.filer_change(business_rnc()), "rnc")
    funding = records.account_funding(dgii.cash_account(service, context))
    if side is not None:
        records.remembered_side(service, context, funding, side, "B0100000060")
    draft_id, _ = records.captured(
        service,
        context,
        ncf,
        funding,
        **{"amount": "300.00", "itbis": "0.00", **money},
    )
    return Draft(service, context, draft_id)


def closed(draft: Draft) -> tuple[dict | None, list[tuple[str, str]]]:
    """Approves the draft and answers its 606 line and the issues that hold it."""

    view = draft.view
    records.approved(draft.service, draft.context, draft.id, view.version)
    manifest, rows = records.rows_606(draft.service, draft.context)
    return (
        rows[0] if rows else None,
        sorted((issue["code"], issue["field"]) for issue in manifest["issues"]),
    )


@dataclass(frozen=True)
class Case:
    steps: tuple[Callable[[Draft], None], ...]
    #: The 606 line's services and goods amounts and its ITBIS; None when held.
    line: tuple[str, str, str] | None
    issues: tuple[tuple[str, str], ...] = ()
    #: The side last typed for the supplier.
    side: str = "goods"


def step(name: str, *args: object, **kwargs: object) -> Callable[[Draft], None]:
    return lambda draft: getattr(draft, name)(*args, **kwargs)


CASES = {
    "services_then_total_and_itbis": Case(
        (step("pick", "09"), step("total", "700.00"), step("itbis", "100.00")),
        ("600.00", "", "100.00"),
        side="services",
    ),
    "goods_pick_then_total_and_itbis": Case(
        (step("pick", "09"), step("total", "700.00"), step("itbis", "100.00")),
        ("", "600.00", "100.00"),
    ),
    "goods_pick_then_itbis_then_total": Case(
        (step("pick", "09"), step("itbis", "100.00"), step("total", "700.00")),
        ("", "600.00", "100.00"),
    ),
    "total_and_itbis_then_pick": Case(
        (step("total", "700.00"), step("itbis", "100.00"), step("pick", "09")),
        ("", "600.00", "100.00"),
    ),
    "total_changed_back": Case(
        (step("pick", "09"), step("total", "700.00"), step("total", "300.00")),
        ("", "300.00", "0.00"),
    ),
    "itbis_changed_back": Case(
        (step("pick", "02"), step("itbis", "50.00"), step("itbis", "0.00")),
        ("300.00", "", "0.00"),
        side="services",
    ),
    "tipo_changed_keeps_the_side": Case(
        (step("pick", "09"), step("pick", "02")),
        ("", "300.00", "0.00"),
    ),
    "tipo_changed_back": Case(
        (step("pick", "09"), step("pick", "02"), step("pick", "09")),
        ("", "300.00", "0.00"),
    ),
    "zero_itbis": Case(
        (step("pick", "09"), step("total", "700.00")),
        ("", "700.00", "0.00"),
    ),
    "itbis_taken_back_to_unknown": Case(
        (step("pick", "09"), step("itbis", "50.00"), step("itbis", None)),
        None,
        (("fiscal_fact_required", "itbis"),),
    ),
    "itbis_above_the_total_for_a_moment": Case(
        (step("pick", "09"), step("itbis", "700.00"), step("total", "4600.00")),
        ("", "3900.00", "700.00"),
    ),
    "itbis_above_the_total_then_pick": Case(
        (step("itbis", "700.00"), step("pick", "09"), step("total", "4600.00")),
        ("", "3900.00", "700.00"),
    ),
    "itbis_left_above_the_total_stays_held": Case(
        (step("pick", "09"), step("itbis", "700.00")),
        None,
        (("fiscal_billed_amount_must_be_positive", "billed_amount"), CONFLICT),
    ),
    "tip_written_after_the_pick": Case(
        (step("pick", "02"), step("tip", "20.00")),
        ("280.00", "", "0.00"),
        side="services",
    ),
    "mixed_split_a_person_typed_agrees": Case(
        (
            step("typed", services_amount="100.00", goods_amount="200.00"),
            step("pick", "09"),
        ),
        ("100.00", "200.00", "0.00"),
    ),
    "a_mixed_split_follows_a_corrected_total": Case(
        (
            step("typed", services_amount="100.00", goods_amount="200.00"),
            step("pick", "09"),
            step("total", "700.00"),
        ),
        ("500.00", "200.00", "0.00"),
    ),
    "a_typed_amount_the_rule_would_also_give_stays": Case(
        (
            step("settled", goods_amount="300.00"),
            step("pick", "09"),
            step("total", "700.00"),
        ),
        ("400.00", "300.00", "0.00"),
    ),
    "the_last_side_stays_against_a_corrected_total": Case(
        (
            step("settled", services_amount="0.00", goods_amount="300.00"),
            step("pick", "09"),
            step("total", "700.00"),
        ),
        ("400.00", "300.00", "0.00"),
    ),
    "a_person_retypes_over_the_pick": Case(
        (
            step("pick", "09"),
            step("typed", services_amount="50.00", goods_amount="250.00"),
            step("total", "700.00"),
        ),
        ("450.00", "250.00", "0.00"),
    ),
    "a_typed_amount_stays_when_the_tipo_changes": Case(
        (step("pick", "09"), step("settled", goods_amount="300.00"), step("pick", "02")),
        ("", "300.00", "0.00"),
    ),
}


@pytest.mark.parametrize("name", CASES)
def test_the_606_line_after_each_order_of_edits(actions, name):  # noqa: ANN001
    service, context, _ = actions
    case = CASES[name]
    draft = drafted(service, context, side=case.side)
    for edit in case.steps:
        edit(draft)
    draft.settled(payment_method="01")

    row, issues = closed(draft)

    assert tuple(issues) == case.issues
    assert (
        None
        if row is None
        else (row["services_amount"], row["goods_amount"], row["itbis"])
    ) == case.line


def test_an_amount_edit_on_an_approved_record_updates_the_606_line(actions):  # noqa: ANN001
    service, context, _ = actions
    draft = drafted(service, context)
    draft.pick("09")
    draft.settled(payment_method="01")
    view = records.approved(service, context, draft.id, draft.view.version)
    assert draft.split == (None, "300.00")

    draft.total("700.00")

    after = draft.view
    assert after.review_state == "accepted"
    assert after.approval_result == view.approval_result
    assert len(after.history) == len(view.history) + 1
    assert draft.split == (None, "700.00")
    manifest, [row] = records.rows_606(service, context)
    assert manifest["issues"] == []
    assert (row["goods_amount"], row["itbis"]) == ("700.00", "0.00")


def test_a_606_write_on_an_approved_record_still_moves_the_amount(actions):  # noqa: ANN001
    service, context, _ = actions
    draft = drafted(service, context, side="services")
    draft.pick("02")
    draft.settled(payment_method="01")
    records.approved(service, context, draft.id, draft.view.version)

    draft.settled(selective_tax="30.00")

    assert draft.split == ("270.00", None)
    manifest, [row] = records.rows_606(service, context)
    assert manifest["issues"] == []
    assert (row["services_amount"], row["selective_tax"]) == ("270.00", "30.00")


def test_a_replay_of_the_same_key_moves_nothing(actions):  # noqa: ANN001
    service, context, _ = actions
    draft = drafted(service, context)
    draft.pick("09")
    version = draft.view.version
    body = ReviewDraft(
        version=version,
        facts=BusinessFactPatch.model_validate(
            {"amount": {"state": "known", "value": "700.00"}}
        ),
    )
    key = str(uuid4())
    first = service.review(context, draft.id, body, key)
    assert first.outcome == "applied", first
    draft.itbis("100.00")
    moved = draft.view

    replay = service.review(context, draft.id, body, key)

    assert replay == first
    assert draft.view.version == moved.version
    assert len(draft.view.history) == len(moved.history)
    assert draft.split == (None, "600.00")


def test_a_side_before_the_total_fills_when_a_person_gives_it(actions):  # noqa: ANN001
    service, context, _ = actions
    draft = drafted(service, context)
    draft.fact("amount", state="owner_does_not_know")
    assert draft.split == (None, None)

    draft.total("700.00")
    assert draft.split == (None, "700.00")


@pytest.mark.parametrize("category", ["09", "02"])
def test_a_tipo_de_gasto_with_no_side_source_fills_nothing(actions, category):  # noqa: ANN001
    service, context, _ = actions
    draft = drafted(service, context, side=None)

    draft.pick(category)
    draft.total("700.00")

    assert draft.split == (None, None)
    draft.settled(payment_method="01")
    row, issues = closed(draft)
    assert row is None
    assert ("fiscal_billed_amount_must_be_positive", "billed_amount") in issues


def test_a_tipo_de_gasto_picked_before_a_read_with_no_kind_fills_nothing(prepared):  # noqa: ANN001
    service, context, *_ = prepared
    capture = service.capture(context, CaptureNote(text="PRÁCTICA compra"), str(uuid4()))
    draft = Draft(service, context, capture.draft_id)
    draft.pick("09")
    target = ExistingDraft(draft_id=UUID(str(draft.id)), version=draft.view.version)
    reading.bind(prepared, target=target)

    read = reading.finish(prepared)

    assert read.outcome == "applied", read
    assert draft.view.facts.amount.value == "250.5"
    assert draft.split == (None, None)


def test_the_tipo_de_gasto_never_moves_the_amount(actions):  # noqa: ANN001
    service, context, _ = actions
    draft = drafted(service, context)
    draft.pick("09")
    assert draft.split == (None, "300.00")

    draft.pick(None)
    assert draft.split == (None, "300.00")

    draft.pick("02")
    assert draft.split == (None, "300.00")


def test_a_person_clears_the_amount_and_it_stays_clear_until_restore(actions):  # noqa: ANN001
    service, context, _ = actions
    draft = drafted(service, context)
    draft.pick("09")
    draft.typed(goods_amount=None)

    draft.total("700.00")
    assert draft.split == (None, None)

    draft.pick("09")
    assert draft.split == (None, None)
    draft.write(montos=MontosReview(restore_inherited=("goods_amount",)))
    assert draft.split == (None, "700.00")


def test_a_retyped_draft_forgets_the_amount_was_worked_out(actions):  # noqa: ANN001
    """The declaration goes with the type, and whose amount it was goes with
    it: a person's amount on the next declaration stays theirs."""

    service, context, _ = actions
    draft = drafted(service, context)
    draft.pick("09")
    draft.fact("kind", value="income")
    draft.write(document_type="venta")
    assert draft.view.dgii.form == "607"
    assert draft.view.dgii.billed_amount == "300.00"
    draft.write(document_type="recibo")
    draft.fact("kind", value="expense")

    draft.settled(category="09", goods_amount="300.00")
    draft.total("700.00")

    # The typed side stays the person's; the other side is the rest of the net.
    assert draft.split == ("400.00", "300.00")



#: Made-up receipts as (Subtotal, ITBIS, Total), and the 606 line's Servicios
#: once accepted, or None when the line is held.
RECEIPTS = {
    "three_decimal_subtotal": (("4237.184", "762.69", "4999.87"), "4237.18"),
    "one_cent_gap": (("98412.37", "17714.23", "116126.61"), "98412.37"),
    "half_cent_subtotal": (("847.455", "152.54", "999.99"), "847.46"),
    "two_cent_gap": (("3310.40", "595.87", "3906.29"), None),
}


def test_lowering_the_total_below_the_saved_side_names_the_hold(actions):  # noqa: ANN001
    service, context, _ = actions
    draft = drafted(service, context)
    draft.settled(category="09", payment_method="01", goods_amount="250.00")
    draft.total("200.00")
    assert draft.split == (None, "250.00")

    line, issues = closed(draft)

    assert line is None
    assert issues == [("fiscal_split_over_net", "billed_amount")]
    [row] = read_report(service.authority, context, ReportRequest()).items
    assert row.missing == ("fiscal_split_over_net",)
    assert draft.view.missing == row.missing


@pytest.mark.parametrize("name", RECEIPTS)
def test_an_accepted_receipt_is_ready_when_its_amounts_add_up_to_the_cent(actions, name):  # noqa: ANN001
    service, context, _ = actions
    (subtotal, itbis, total), servicios = RECEIPTS[name]
    draft = drafted(service, context, side="services", amount=total, itbis=itbis)
    draft.write(montos=MontosReview(net_amount={"state": "known", "value": subtotal}))
    draft.pick("02")
    draft.settled(payment_method="01")

    line, issues = closed(draft)

    [row] = read_report(service.authority, context, ReportRequest()).items
    held = servicios is None
    assert row.missing == (("detail_missing",) if held else ())
    assert issues == ([CONFLICT] if held else [])
    assert (line and line["services_amount"]) == servicios
    assert draft.view.amounts_check.state == ("difference" if held else "adds_up")
