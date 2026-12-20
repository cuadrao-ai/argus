from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from argus.domain.business.reporting import ReportIdentity
from argus.domain.business.reporting_query import (
    ExcludedPersonal,
    ReportFilters,
    ReportRecord,
    ReportRequest,
    matching_records,
    run_query,
)
from faker import Faker
from pydantic import ValidationError

IDENTITY = ReportIdentity("business", "actor", "owner", "grant", "")
#: The current 606/607 verdict that `with_export_verdicts` pairs with each stage.
FISCAL_DATA_BY_STAGE = {
    "needs_fiscal_data": "missing",
    "ready_for_export": "complete",
}
NOW = datetime(2026, 10, 31, 23, tzinfo=timezone.utc)


def record(identifier="draft:one", **changes):
    values = dict(
        row_id=identifier,
        revision=1,
        report_date=date(2026, 10, 1),
        date_basis="document_issue",
        currency="DOP",
        gross_amount="100.00",
        family="purchase",
        money_kind="expense",
    )
    if changes.get("stage") in FISCAL_DATA_BY_STAGE:
        values["fiscal_data"] = FISCAL_DATA_BY_STAGE[changes["stage"]]
    return ReportRecord(**(values | changes))


def run(rows, filters=None, **changes):
    return run_query(
        IDENTITY,
        rows,
        ReportRequest(filters=filters or ReportFilters(), **changes),
        NOW,
        matching_ids=frozenset(),
    )


@pytest.mark.parametrize(
    ("families", "form"),
    [(["purchase"], "606"), (["sale"], "607"), ([], None), (["purchase", "sale"], None)],
)
def test_export_form_is_known_from_the_report_even_with_no_matching_rows(families, form):
    answer = run([], ReportFilters(record_families=families))
    assert answer.matching_count == 0
    if form == "607":
        assert answer.model_dump()["dgii_file_form"] == form
    else:
        assert "dgii_file_form" not in answer.model_dump()
    assert answer.dgii_export_form == (form if form == "606" else None)


def test_all_matches_are_counted_before_page_and_unknown_dates_are_honest():
    rows = [record(f"draft:{i:02}") for i in range(30)] + [
        record("unknown").model_copy(update={"report_date": None})
    ]
    result = run(rows, page=2)
    assert result.matching_count == 31
    assert result.page_count == 2
    assert len(result.items) == 6
    assert result.items[-1].row_id == "unknown"
    bounded = run(
        rows,
        ReportFilters(
            period={"kind": "custom", "from_date": "2026-10-01", "to_date": "2026-10-31"}
        ),
    )
    assert bounded.matching_count == 30
    assert bounded.excluded_unknown_dates == 1


def latest_month(**changes):
    return ReportFilters(period={"kind": "latest_month"}, **changes)


def test_latest_month_is_the_month_of_the_newest_dated_record():
    rows = [
        record("may", report_date=date(2026, 5, 30)),
        record("august", report_date=date(2026, 8, 2)),
        record("undated").model_copy(update={"report_date": None}),
    ]
    result = run(rows, latest_month())
    assert result.resolved_period.from_date == date(2026, 8, 1)
    assert result.resolved_period.to_date == date(2026, 8, 31)
    assert [row.row_id for row in result.items] == ["august"]
    assert result.excluded_unknown_dates == 1


def test_latest_month_is_the_current_month_when_no_record_has_a_date():
    undated = record("undated").model_copy(update={"report_date": None})
    for rows in ([], [undated]):
        period = run(rows, latest_month()).resolved_period
        assert (period.from_date, period.to_date) == (
            date(2026, 10, 1),
            date(2026, 10, 31),
        )


def test_the_other_filters_do_not_move_the_latest_month():
    rows = [
        record("may", report_date=date(2026, 5, 30), counterparty="Colmado"),
        record("august", report_date=date(2026, 8, 2), counterparty="Ferretería"),
    ]
    result = run(rows, latest_month(q="colmado"))
    assert result.resolved_period.from_date == date(2026, 8, 1)
    assert result.matching_count == 0


def test_the_records_and_the_answer_share_the_latest_month():
    rows = [
        record("may", report_date=date(2026, 5, 30)),
        record("august", report_date=date(2026, 8, 2)),
    ]
    request = ReportRequest(filters=latest_month())
    assert [
        row.row_id
        for row in matching_records(rows, request, NOW, matching_ids=frozenset())
    ] == ["august"]


def test_latest_month_ignores_records_dated_after_today():
    future = Faker().date_between(date(2027, 1, 1), date(2099, 12, 31))
    rows = [
        record("october", report_date=date(2026, 10, 15)),
        record("mistyped", report_date=future),
        record("december_9999", report_date=date(9999, 12, 9)),
    ]
    result = run(rows, latest_month())
    assert result.resolved_period.from_date == date(2026, 10, 1)
    assert result.resolved_period.to_date == date(2026, 10, 31)
    assert [row.row_id for row in result.items] == ["october"]


def test_latest_month_is_the_current_month_when_every_record_is_in_the_future():
    rows = [
        record(
            "future", report_date=Faker().date_between(date(2027, 1, 1), date(2099, 1, 1))
        ),
        record("december_9999", report_date=date(9999, 12, 9)),
    ]
    result = run(rows, latest_month())
    assert result.resolved_period.from_date == date(2026, 10, 1)
    assert result.resolved_period.to_date == date(2026, 10, 31)
    assert not result.items


def test_a_future_record_is_reachable_by_choosing_its_period():
    rows = [record("december_9999", report_date=date(9999, 12, 9))]
    result = run(
        rows,
        ReportFilters(
            period={"kind": "custom", "from_date": "9999-12-01", "to_date": "9999-12-31"}
        ),
    )
    assert [row.row_id for row in result.items] == ["december_9999"]


def test_latest_month_takes_no_dates():
    with pytest.raises(ValidationError):
        ReportFilters(period={"kind": "latest_month", "from_date": "2026-08-01"})


def test_amount_uses_original_gross_and_exact_currency():
    row = record(recorded_amount="25.00", linked_activity_ids=("activity",))
    assert (
        run(
            [row],
            ReportFilters(currencies=("DOP",), amount_min="100.00", amount_max="100.00"),
        ).matching_count
        == 1
    )
    assert (
        run([row], ReportFilters(currencies=("DOP",), amount_max="25.00")).matching_count
        == 0
    )
    with pytest.raises(ValidationError):
        ReportFilters(amount_min="1.00")
    with pytest.raises(ValidationError):
        ReportFilters(currencies=("DOP",), amount_min="1.001")
    with pytest.raises(ValidationError):
        ReportFilters(currencies=("DOP", "USD"), amount_min="1")


def test_exact_counterparty_does_not_merge_names():
    one = record("one", counterparty="Same % shop", counterparty_key="101234567")
    two = record("two", counterparty="Same % shop", counterparty_key=None)
    assert (
        run([one, two], ReportFilters(counterparties=("101234567",))).matching_count == 1
    )
    assert run([one, two]).matching_count == 2


def test_relative_recipe_rolls_forward_and_fingerprint_ignores_page():
    request = ReportRequest(filters={"period": {"kind": "this_month"}})
    rows = [record()]
    first = run_query(IDENTITY, rows, request, NOW, matching_ids=frozenset())
    second = run_query(
        IDENTITY,
        rows,
        request,
        datetime(2026, 11, 1, 5, tzinfo=timezone.utc),
        matching_ids=frozenset(),
    )
    assert first.resolved_period.from_date == date(2026, 10, 1)
    assert second.resolved_period.from_date == date(2026, 11, 1)
    assert first.fingerprint != second.fingerprint
    assert (
        first.fingerprint
        == run_query(
            IDENTITY,
            rows,
            request.model_copy(update={"page": 2}),
            NOW,
            matching_ids=frozenset(),
        ).fingerprint
    )


def test_filter_groups_and_unknown_categories():
    rows = [
        record("a", family="purchase", category_key="uncategorized"),
        record("b", family="sale", category_key="travel"),
    ]
    filters = ReportFilters(
        record_families=("purchase", "sale"), categories=("uncategorized",)
    )
    assert [row.row_id for row in run(rows, filters).items] == ["a"]
    with pytest.raises(ValidationError):
        ReportFilters(payment_status="paid")
    with pytest.raises(ValidationError):
        ReportRequest(page_size=20)


def test_currency_totals_distinguish_gross_recorded_and_proposed():
    rows = [
        record(
            "one",
            recorded_amount="25.00",
            linked_activity_ids=("a",),
            money_kind="expense",
        ),
        record("two", proposed_amount="100.00", money_kind="expense"),
        record("usd", proposed_amount="10.00", money_kind="expense").model_copy(
            update={"currency": "USD", "gross_amount": "10.00"}
        ),
        record("credit", document_kind="credit_note", adjustment_effect="unknown"),
    ]
    result = run(rows)
    buckets = {(item.currency, item.basis): item for item in result.totals}
    assert buckets["DOP", "recorded_activity_amount"].known_amount_minor == 2500
    assert buckets["DOP", "proposed_activity_amount"].known_amount_minor == 10000
    assert buckets["DOP", "document_gross_amount"].known_amount_minor == 20000
    assert buckets["DOP", "document_credit_adjustment"].amount_minor is None
    assert Decimal(buckets["USD", "proposed_activity_amount"].amount_minor) == 1000


def test_a_personal_row_counts_only_as_a_purchase_the_accountant_put_in_the_606():
    rows = [
        record("business", recorded_amount="5.00", linked_activity_ids=("a",)),
        record(
            "personal", recorded_amount="25.00", linked_activity_ids=("b",), personal=True
        ),
        record(
            "declined",
            recorded_amount="1.00",
            linked_activity_ids=("e",),
            personal=True,
            include_606=False,
        ),
        record(
            "included",
            recorded_amount="40.00",
            linked_activity_ids=("c",),
            personal=True,
            include_606=True,
        ),
        record(
            "sale",
            recorded_amount="70.00",
            linked_activity_ids=("d",),
            family="sale",
            money_kind="income",
            personal=True,
            include_606=True,
        ),
    ]
    result = run(rows)
    buckets = {(item.kind, item.basis): item for item in result.totals}
    assert buckets["expense", "recorded_activity_amount"].known_amount_minor == 4500
    assert buckets["expense", "recorded_activity_amount"].matching_count == 2
    assert ("income", "recorded_activity_amount") not in buckets
    assert result.excluded_personal == ExcludedPersonal(income=1, expense=2)


def test_a_personal_open_draft_stays_out_of_the_proposed_total():
    rows = [
        record("business", proposed_amount="40.00"),
        record("personal", proposed_amount="100.00", personal=True),
    ]
    buckets = {(item.kind, item.basis): item for item in run(rows).totals}
    proposed = buckets["expense", "proposed_activity_amount"]
    assert (proposed.matching_count, proposed.known_amount_minor) == (1, 4000)


def test_duplicate_public_anchor_and_effect_are_refused():
    with pytest.raises(ValueError, match="duplicate"):
        run([record(), record()])
    with pytest.raises(ValueError, match="duplicate"):
        run(
            [
                record("a", linked_activity_ids=("effect",)),
                record("b", linked_activity_ids=("effect",)),
            ]
        )


def test_sale_and_validated_credit_have_signed_document_adjustment_not_cash_net():
    rows = [
        record(
            "sale",
            family="sale",
            money_kind="income",
            gross_amount="100.00",
            recorded_amount="100.00",
            linked_activity_ids=("income",),
        ),
        record(
            "credit",
            family="sale",
            money_kind="income",
            gross_amount="20.00",
            recorded_amount="20.00",
            linked_activity_ids=("credit-effect",),
            document_kind="credit_note",
            adjustment_effect="known",
        ),
    ]
    result = run(rows)
    buckets = {item.basis: item for item in result.totals}
    assert buckets["document_gross_amount"].amount_minor == 10000
    assert buckets["document_credit_adjustment"].amount_minor == -2000
    assert buckets["document_credit_adjustment"].amount == "-20.00"
    assert buckets["document_credit_adjustment"].known_amount == "-20.00"
    assert buckets["document_family_amount"].amount_minor == 8000
    assert buckets["recorded_activity_amount"].amount_minor == 12000
    assert (
        run(rows, ReportFilters(currencies=("DOP",), amount_max="20.00")).matching_count
        == 1
    )


def test_unknown_currency_and_filtered_unknown_date_count_are_explicit():
    rows = [
        record("missing", currency=None, report_date=None),
        record("other", family="sale", report_date=None),
    ]
    result = run(
        rows, ReportFilters(record_families=("purchase",), period={"kind": "this_month"})
    )
    assert result.excluded_unknown_dates == 1
    unknown = run(rows).totals
    assert any(total.currency is None and total.amount_minor is None for total in unknown)
    assert not any(total.currency == "unknown" for total in unknown)


def test_same_tax_identity_uses_one_name_and_same_name_never_merges_identities():
    rows = [
        record("a", counterparty="First label", counterparty_key="101234567"),
        record("b", counterparty="Second label", counterparty_key="101234567"),
        record("c", counterparty="First label", counterparty_key="109876543"),
    ]
    result = run(rows, ReportFilters(counterparties=("101234567",)))
    assert {row.row_id for row in result.items} == {"a", "b"}
    assert result.counterparties[0].labels == ("First label",)


def test_unlinked_credit_makes_its_own_document_family_final_incomplete():
    """A supplier's credit note is a purchase; until it is linked its
    adjustment is unknown, so the purchases total is open and the sales
    total is untouched."""

    rows = [
        record("sale", family="sale", money_kind="income"),
        record("bought"),
        record(
            "unlinked",
            money_kind="refund",
            document_kind="credit_note",
            gross_amount="20.00",
            adjustment_effect="unknown",
        ),
    ]
    answer = run(rows)
    families = {
        total.kind: total
        for total in answer.totals
        if total.basis == "document_family_amount"
    }
    assert (families["expense"].known_amount, families["expense"].amount) == (
        "100.00",
        None,
    )
    assert families["expense"].unknown_count == 1
    assert (families["income"].amount, families["income"].unknown_count) == (
        "100.00",
        0,
    )


def test_exact_amount_strings_survive_large_values_and_aggregate_over_bigint():
    rows = [
        record(
            "large",
            gross_amount="92233720368547758.07",
            recorded_amount="92233720368547758.07",
            linked_activity_ids=("large-effect",),
        ),
        record(
            "small",
            gross_amount="1.00",
            recorded_amount="1.00",
            linked_activity_ids=("small-effect",),
        ),
    ]
    single = run(rows[:1]).model_dump(mode="json")
    aggregate = run(rows).model_dump(mode="json")
    for basis in ("recorded_activity_amount", "document_gross_amount"):
        first = next(total for total in single["totals"] if total["basis"] == basis)
        combined = next(total for total in aggregate["totals"] if total["basis"] == basis)
        assert first["amount_minor"] > 2**53
        assert first["known_amount"] == first["amount"] == "92233720368547758.07"
        assert combined["amount_minor"] > 2**63 - 1
        assert combined["known_amount"] == combined["amount"] == "92233720368547759.07"


@pytest.mark.parametrize(
    "filters",
    [
        {},
        {"record_families": []},
        {"record_families": ["sale", "purchase"]},
        {"record_families": ["purchase", "sale"]},
    ],
)
def test_omitted_empty_or_both_families_return_purchases_and_sales(filters):
    rows = [
        record("purchase"),
        record("sale", family="sale", money_kind="income"),
    ]
    answer = run(rows, ReportFilters.model_validate(filters))
    assert {row.row_id for row in answer.items} == {"purchase", "sale"}
    assert answer.matching_count == 2
    assert {total.kind for total in answer.totals} == {"expense", "income"}


@pytest.mark.parametrize("invalid", [("unknown",), ("sale", "unknown"), None, "sale"])
def test_record_family_rejects_malformed_selection(invalid):
    with pytest.raises(ValidationError):
        ReportFilters(record_families=invalid)


@pytest.mark.parametrize("family,kind", [("purchase", "expense"), ("sale", "income")])
def test_single_family_scopes_rows_money_and_fiscal_count_but_not_period_counts(
    family, kind
):
    rows = [
        record("purchase", stage="needs_fiscal_data"),
        record("sale", family="sale", money_kind="income", stage="needs_fiscal_data"),
        record(
            "ready-sale",
            family="sale",
            money_kind="income",
            stage="ready_for_export",
            export_line=True,
        ),
        record("ready-purchase", stage="ready_for_export"),
    ]
    answer = run(rows, ReportFilters(record_families=(family,)))
    assert all(row.family == family for row in answer.items)
    assert answer.matching_count == 2
    assert {total.kind for total in answer.totals} == {kind}
    assert answer.overview.needs_fiscal_data == 1
    assert answer.overview.ready_for_export == 2
    assert answer.overview.export_lines == 1


@pytest.mark.parametrize(
    "choice,expected",
    [
        (None, {"ready", "missing", "unresolved", "excluded", "technical"}),
        ("complete", {"ready"}),
        ("missing", {"missing"}),
    ],
)
def test_fiscal_data_filter_uses_export_projection_and_card_predicate(choice, expected):
    rows = [
        record(
            "ready", stage="ready_for_export", export_line=True, fiscal_data="complete"
        ),
        record("missing", stage="needs_fiscal_data"),
        record("unresolved", stage="needs_review"),
        record("excluded", stage="ready_for_export", fiscal_data=None),
        record("technical", technical_state="unsupported"),
    ]
    answer = run(rows, ReportFilters(fiscal_data=choice))
    assert {row.row_id for row in answer.items} == expected
    assert answer.overview.needs_fiscal_data == int("missing" in expected)


def test_counterparty_name_uses_latest_date_then_row_id_within_selected_family():
    rows = [
        record(
            "z", counterparty_key="same", counterparty="Old", report_date=date(2025, 1, 1)
        ),
        record(
            "b",
            counterparty_key="same",
            counterparty="Other tie",
            report_date=date(2026, 10, 2),
        ),
        record(
            "a",
            counterparty_key="same",
            counterparty="Latest",
            report_date=date(2026, 10, 2),
        ),
        record(
            "undated", counterparty_key="same", counterparty="Undated", report_date=None
        ),
        record("sale", family="sale", counterparty_key="client", counterparty="Client"),
    ]
    filters = ReportFilters(record_families=("purchase",), period={"kind": "last_month"})
    answer = run(list(reversed(rows)), filters)
    assert [(option.key, option.labels) for option in answer.counterparties] == [
        ("same", ("Latest",))
    ]
    sales = run(rows, ReportFilters(record_families=("sale",)))
    assert [(option.key, option.labels) for option in sales.counterparties] == [
        ("client", ("Client",))
    ]


@pytest.mark.parametrize(
    "verdict,expected",
    [(None, "complete"), (("missing_ncf",), "missing"), ("absent", None)],
)
def test_stage_and_fiscal_data_follow_the_current_verdict(verdict, expected):
    from argus.domain.business.dgii_export import LineAssessment
    from argus.domain.business.reporting_projection import with_export_verdicts

    from tests.dgii.test_606_review_and_rnc import purchase

    # A projected row has no verdict until `with_export_verdicts` judges it.
    row = record(
        "row",
        stage="ready_for_export",
        linked_activity_ids=("activity",),
        fiscal_data=None,
    )
    verdicts = (
        {}
        if verdict == "absent"
        else {
            "activity": LineAssessment(
                purchase(),
                None
                if verdict is None
                else ({"code": "fiscal_fact_required", "field": "ncf"},),
            )
        }
    )
    [judged] = with_export_verdicts((row,), verdicts)
    assert judged.fiscal_data == expected
    assert judged.stage == (
        "needs_fiscal_data" if expected == "missing" else "ready_for_export"
    )


@pytest.mark.parametrize(
    "stage,technical",
    [("needs_review", None), (None, "processing"), (None, "evidence_unavailable")],
)
def test_waiting_and_technical_rows_have_no_fiscal_choice(stage, technical):
    from argus.domain.business.dgii_export import LineAssessment
    from argus.domain.business.reporting_projection import with_export_verdicts

    from tests.dgii.test_606_review_and_rnc import purchase

    row = record(
        "row", stage=stage, technical_state=technical, linked_activity_ids=("activity",)
    )
    [judged] = with_export_verdicts(
        (row,), {"activity": LineAssessment(purchase(), None)}
    )
    assert judged.fiscal_data is None


def test_counterparty_uses_latest_nonempty_name_before_falling_back_to_identity():
    rows = [
        record(
            "new",
            counterparty_key="named",
            counterparty=None,
            report_date=date(2026, 10, 20),
        ),
        record(
            "old",
            counterparty_key="named",
            counterparty="Known name",
            report_date=date(2026, 10, 1),
        ),
        record("unknown", counterparty_key="unnamed", counterparty=None),
    ]
    assert [(option.key, option.labels) for option in run(rows).counterparties] == [
        ("named", ("Known name",)),
        ("unnamed", ("unnamed",)),
    ]


def test_empty_business_offers_every_expense_type_in_code_order():
    from argus.domain.business.dgii_codes import EXPENSE_TYPES

    answer = run([]).model_dump(mode="json")
    assert answer["expense_types"] == [
        {"code": code, "label": EXPENSE_TYPES[code]} for code in sorted(EXPENSE_TYPES)
    ]
    assert "funding_sources" not in answer


@pytest.mark.parametrize(
    "field,value",
    [
        ("funding_sources", ["synthetic-private-value"]),
        ("document_kinds", ["credit_note"]),
        ("fiscal_classifications", ["B01"]),
        ("ready", True),
    ],
)
def test_retired_filter_is_dropped_and_only_its_name_is_logged(faker, field, value):
    from argus.domain.business.reporting_views import SavedView, ViewFilters
    from loguru import logger

    recipe = {"filters": {"q": "preserved", field: value}}
    messages = []
    sink = logger.add(lambda event: messages.append(event.record["message"]))
    try:
        posted = ReportRequest.model_validate(recipe)
        saved = SavedView(
            id=faker.uuid4(),
            name="Synthetic view",
            recipe=recipe,
            version=1,
            created_at=NOW,
            updated_at=NOW,
        )
    finally:
        logger.remove(sink)
    assert posted.filters == ReportFilters(q="preserved")
    assert saved.recipe.filters == ViewFilters(q="preserved")
    assert messages == [f"Dropped retired report filter {field}"] * 2
