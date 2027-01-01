"""The Listos rule as a table, with no database: each gap has one reason, the
first gap names a receipt with several, every row sits in one count, and one
function gives every Bandeja row its label. An accept goes over a gap only
when a person may accept over it and the accept names it."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timezone
from uuid import uuid4

import pytest
from argus.domain.business.bandeja_group import (
    READ_FAILURES,
    READ_HELD,
    RULE,
    DraftStanding,
    confirmable_gaps,
    email_group,
    group_of,
    listo_gaps,
    listo_reason,
    note_group,
    refusing,
    upload_day,
    year_suggestion,
    year_to_check,
)
from argus.domain.business.contracts.dossier import ReviewFlag
from argus.domain.business.contracts.facts import (
    BusinessFacts,
    FiscalFacts,
    Known,
    Unknown,
    WholeBusinessShare,
)
from argus.domain.business.receipt_activity import inbox_counts

SOURCES = (uuid4(),)


def known(value: object) -> Known:
    return Known(value=value, origin="extracted", source_ids=SOURCES)


FACTS = BusinessFacts(
    kind=known("expense"),
    amount=known("1180"),
    currency=known("DOP"),
    occurred_on=known(date(2026, 10, 6)),
    counterparty=known("FERRETERIA PRUEBA"),
    fiscal=FiscalFacts(
        rnc=known("199990021"), ncf=known("B0100000011"), itbis=known("180")
    ),
)
LISTO = DraftStanding(
    draft_id=str(uuid4()),
    version=2,
    document_type="recibo",
    facts=FACTS,
    read="finished",
    read_attention=None,
    credit_note=False,
    ecf_failed=False,
    repeated=None,
    blockers=(),
    flags=(),
)
OPEN_VIEW = {"status": "review_ready", "attention": None, "read_pending": False}


def with_facts(**changes: object) -> DraftStanding:
    return replace(LISTO, facts=FACTS.model_copy(update=changes))


def with_fiscal(**changes: object) -> DraftStanding:
    return with_facts(fiscal=FACTS.fiscal.model_copy(update=changes))


def test_a_draft_with_nothing_missing_is_listo() -> None:
    assert listo_reason(LISTO) is None
    assert group_of(OPEN_VIEW, LISTO) == {
        "group": "listo",
        "reason": None,
        "label": "ready",
        "draft_id": LISTO.draft_id,
        "version": 2,
    }


@pytest.mark.parametrize(
    ("reason", "expected"),
    [(None, "listo"), ("missing_rnc", "attention"), ("duplicate", "attention")],
)
def test_draft_group_uses_the_presence_of_a_gap(reason, expected) -> None:  # noqa: ANN001
    from argus.domain.business import bandeja_group

    assert bandeja_group.draft_group(reason) == expected


@pytest.mark.parametrize(
    ("draft", "reason"),
    [
        (replace(LISTO, read="none"), "not_read"),
        (replace(LISTO, read="unclear"), "check_details"),
        (replace(LISTO, read_attention="several_purchases"), "several_purchases"),
        (replace(LISTO, read_attention="no_purchase_found"), "no_purchase_found"),
        (replace(LISTO, repeated="open"), "duplicate"),
        (replace(LISTO, blockers=("possible_duplicate",)), "duplicate"),
        (replace(LISTO, credit_note=True), "credit_note"),
        (with_facts(counterparty=Unknown()), "missing_merchant"),
        (with_facts(occurred_on=Unknown()), "missing_date"),
        (with_facts(amount=Unknown()), "missing_amount"),
        (with_facts(currency=Unknown()), "missing_currency"),
        (with_facts(fiscal=None), "missing_rnc"),
        (with_fiscal(rnc=Unknown()), "missing_rnc"),
        (
            with_facts(receipt_state=known("no_receipt"), fiscal=None),
            "sin_comprobante",
        ),
        (
            with_facts(
                receipt_state=known("informal_receipt"),
                fiscal=FACTS.fiscal.model_copy(update={"ncf": Unknown()}),
            ),
            "sin_comprobante",
        ),
        (with_fiscal(rnc=known("12345")), "invalid_rnc"),
        (
            replace(
                LISTO,
                flags=(ReviewFlag(code="rnc_check_digit", field="rnc", confirm=True),),
            ),
            "invalid_rnc",
        ),
        (with_fiscal(ncf=Unknown()), "missing_ncf"),
        (
            replace(
                LISTO,
                flags=(ReviewFlag(code="ncf_malformed", field="ncf", confirm=True),),
            ),
            "invalid_ncf",
        ),
        (replace(LISTO, ecf_failed=True), "ecf_check_failed"),
        (with_fiscal(itbis=Unknown()), "missing_itbis"),
        (
            replace(
                LISTO,
                flags=(ReviewFlag(code="itbis_high", field="itbis", confirm=False),),
            ),
            "review_flag",
        ),
        (replace(LISTO, blockers=("business_questions_unresolved",)), "blocked"),
        (replace(LISTO, sender="new"), "unverified_sender"),
    ],
)
def test_each_gap_has_its_reason(draft: DraftStanding, reason: str) -> None:
    assert listo_reason(draft) == reason
    found = group_of(OPEN_VIEW, draft)
    assert (found["group"], found["reason"], found["label"]) == (
        "attention",
        reason,
        "needs_attention",
    )


@pytest.mark.parametrize(
    "draft",
    [
        pytest.param(with_facts(kind=known("income")), id="a sale"),
        pytest.param(with_facts(currency=known("USD")), id="a foreign currency"),
        pytest.param(
            with_facts(
                business_share=Known(
                    value=WholeBusinessShare(kind="none"),
                    origin="owner_stated",
                    source_ids=SOURCES,
                )
            ),
            id="marked Personal",
        ),
    ],
)
def test_a_clean_sale_personal_or_foreign_draft_is_listo(draft: DraftStanding) -> None:
    assert listo_reason(draft) is None
    found = group_of(OPEN_VIEW, draft)
    assert (found["group"], found["label"]) == ("listo", "ready")


@pytest.mark.parametrize(
    "draft",
    [with_facts(fiscal=None), with_fiscal(rnc=Unknown()), with_fiscal(rnc=known("  "))],
)
def test_a_blank_rnc_is_missing_and_never_also_invalid(draft: DraftStanding) -> None:
    gaps = listo_gaps(draft)
    assert "missing_rnc" in gaps and "invalid_rnc" not in gaps


def test_a_stated_no_comprobante_on_a_record_with_a_number_is_no_gap() -> None:
    assert listo_reason(with_facts(receipt_state=known("no_receipt"))) is None


def test_an_authorized_sender_is_no_gap() -> None:
    assert listo_reason(replace(LISTO, sender="authorized")) is None


def test_a_receipt_with_several_gaps_names_the_first_in_rule_order() -> None:
    draft = with_fiscal(ncf=Unknown(), itbis=Unknown())
    assert listo_reason(replace(draft, read="unclear")) == "check_details"
    assert listo_reason(draft) == "missing_ncf"
    order = [gap.reason for gap in RULE]
    assert order.index("missing_ncf") < order.index("missing_itbis")
    assert order[-1] == "unverified_sender"


@pytest.mark.parametrize(
    ("view", "reason"),
    [
        (
            {**OPEN_VIEW, "status": "needs_attention", "attention": "unreadable"},
            "unreadable",
        ),
        ({**OPEN_VIEW, "status": "saved"}, "not_read"),
        ({**OPEN_VIEW, "status": "queued"}, "not_read"),
        (OPEN_VIEW, "check_details"),
    ],
)
def test_a_row_with_no_open_draft_says_why(view: dict, reason: str) -> None:
    assert group_of(view, None) == {
        "group": "attention",
        "reason": reason,
        "label": "cant_read" if reason == "unreadable" else "needs_attention",
        "draft_id": None,
        "version": None,
    }


def failed(attention: str) -> dict:
    return {**OPEN_VIEW, "status": "needs_attention", "attention": attention}


def test_the_read_failure_words_are_the_eight_the_list_names() -> None:
    assert READ_FAILURES == {
        "unreadable",
        "ai_unavailable",
        "interrupted",
        "outcome_unknown",
        "source_unavailable",
        "read_deadline_passed",
        "answer_cut_off",
        "not_a_receipt",
    }


@pytest.mark.parametrize("attention", sorted(READ_FAILURES))
def test_a_read_that_failed_could_not_be_read_and_needs_a_person(attention: str) -> None:
    found = group_of(failed(attention), None)
    assert (found["group"], found["reason"], found["label"]) == (
        "attention",
        attention,
        "cant_read",
    )


@pytest.mark.parametrize(
    "attention", ["duplicate", "several_purchases", "no_purchase_found", "other"]
)
def test_any_other_attention_word_needs_attention(attention: str) -> None:
    found = group_of(failed(attention), LISTO)
    assert (found["group"], found["label"]) == ("attention", "needs_attention")


@pytest.mark.parametrize("attention", sorted(READ_HELD))
def test_a_read_the_limit_holds_waits_as_reading(attention: str) -> None:
    assert READ_HELD == {"read_budget_day", "read_budget_month"}
    assert group_of(failed(attention), None) == {
        "group": "reading",
        "reason": "reading",
        "label": "reading",
        "draft_id": None,
        "version": None,
    }


def test_a_draft_being_accepted_is_ready_and_names_nothing_to_approve() -> None:
    assert group_of(OPEN_VIEW, None, accepting=True) == {
        "group": "listo",
        "reason": None,
        "label": "ready",
        "draft_id": None,
        "version": None,
    }


def test_a_confirmed_receipt_is_accepted_and_a_dismissed_one_has_no_label() -> None:
    confirmed = group_of({**OPEN_VIEW, "status": "confirmed"}, None)
    assert (confirmed["group"], confirmed["label"]) == (None, "accepted")
    dismissed = group_of({**OPEN_VIEW, "status": "dismissed"}, None)
    assert (dismissed["group"], dismissed["label"]) == (None, None)
    email = group_of({**OPEN_VIEW, "status": "confirmed", "email_original": True}, None)
    assert (email["group"], email["label"]) == (None, None)
    deleted = group_of({**OPEN_VIEW, "status": "dismissed", "deleted": {"at": "x"}}, None)
    assert (deleted["group"], deleted["label"]) == ("eliminados", None)


@pytest.mark.parametrize(
    ("state", "deleted", "group", "label", "named"),
    [
        ("open", False, "attention", "needs_attention", True),
        ("accepting", False, "listo", "ready", False),
        ("accepted", False, None, "accepted", False),
        ("dismissed", False, None, None, False),
        ("dismissed", True, "eliminados", None, False),
    ],
)
def test_a_note_takes_its_label_from_the_same_owner(
    state: str, deleted: bool, group: str | None, label: str | None, named: bool
) -> None:
    draft_id = str(uuid4())
    found = note_group(state, deleted=deleted, draft_id=draft_id, version=3)
    assert (found["group"], found["label"]) == (group, label)
    assert (found["draft_id"], found["version"]) == ((draft_id, 3) if named else (None, None))


@pytest.mark.parametrize(
    ("standing", "group", "label"),
    [
        ("reading", "reading", "reading"),
        ("no_receipt", "attention", "needs_attention"),
        (None, None, None),
    ],
)
def test_an_email_takes_its_label_from_the_same_owner(
    standing: str | None, group: str | None, label: str | None
) -> None:
    found = email_group(standing)
    assert (found["group"], found["label"]) == (group, label)
    assert set(found) == set(group_of(OPEN_VIEW, LISTO))


def test_a_receipt_still_being_read_waits_in_its_own_group() -> None:
    view = {**OPEN_VIEW, "read_pending": True}
    assert group_of(view, None)["group"] == "reading"
    assert group_of(view, LISTO)["group"] == "reading"
    assert group_of(view, None)["reason"] == "reading"
    assert group_of(view, None)["label"] == "reading"


@pytest.mark.parametrize(
    "view",
    [
        {**OPEN_VIEW, "status": "confirmed"},
        {**OPEN_VIEW, "status": "dismissed"},
        {**OPEN_VIEW, "email_original": True},
    ],
)
def test_a_closed_receipt_and_the_email_itself_have_no_group(view: dict) -> None:
    assert group_of(view, LISTO)["group"] is None


def test_every_row_the_bandeja_lists_is_in_one_count() -> None:
    reading = {**OPEN_VIEW, "read_pending": True}
    views = [
        {**OPEN_VIEW, "bandeja_group": group_of(OPEN_VIEW, LISTO)},
        {
            **OPEN_VIEW,
            "bandeja_group": group_of(OPEN_VIEW, with_fiscal(ncf=Unknown())),
        },
        {**reading, "bandeja_group": group_of(reading, None)},
        {**OPEN_VIEW, "status": "confirmed"},
    ]
    counts = inbox_counts(views, notes=2, emails=["reading", "no_receipt"])
    assert counts["bandeja_listo_count"] == 1
    assert counts["bandeja_attention_count"] == 4
    assert counts["pending_review_count"] == 7


def test_a_row_the_read_limit_holds_is_listed_and_in_neither_tab() -> None:
    held = failed("read_budget_day")
    accepting = {**OPEN_VIEW, "bandeja_group": group_of(OPEN_VIEW, None, accepting=True)}
    views = [{**held, "bandeja_group": group_of(held, None)}, accepting]
    counts = inbox_counts(views, notes=2, accepting_notes=1)
    assert counts["pending_review_count"] == 4
    assert counts["bandeja_listo_count"] == 2
    assert counts["bandeja_attention_count"] == 1
    assert "needs_attention_count" not in counts


UPLOADED = datetime(2026, 11, 5, 15, 0, tzinfo=timezone.utc)


def dated(day: date, origin: str = "extracted", at: datetime = UPLOADED) -> DraftStanding:
    """LISTO with this issue date, on a document that arrived at ``at``."""

    issued = Known(value=day, origin=origin, source_ids=SOURCES)
    return replace(with_facts(occurred_on=issued), uploaded_on=upload_day(at))


NEW_YEAR = datetime(2027, 1, 1, 15, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    ("read", "at", "offered"),
    [
        pytest.param(date(2024, 11, 4), UPLOADED, date(2026, 11, 4), id="two years back"),
        pytest.param(date(2025, 11, 5), UPLOADED, date(2026, 11, 5), id="one year back to the day"),
        pytest.param(date(2024, 12, 28), NEW_YEAR, date(2026, 12, 28), id="never a day to come"),
        pytest.param(date(2024, 2, 29), UPLOADED, date(2026, 2, 28), id="29 feb in a common year"),
        pytest.param(date(2027, 3, 4), UPLOADED, date(2026, 3, 4), id="a year to come"),
        pytest.param(date(26, 10, 5), UPLOADED, date(2026, 10, 5), id="year 0026"),
    ],
)
def test_a_read_date_that_came_round_again_before_the_upload_needs_a_person(
    read: date, at: datetime, offered: date
) -> None:
    draft = dated(read, at=at)

    assert year_suggestion(draft.facts, draft.uploaded_on) == offered
    assert year_to_check(draft.facts, draft.uploaded_on)
    found = group_of(OPEN_VIEW, draft)
    assert (found["group"], found["reason"]) == ("attention", "check_details")


@pytest.mark.parametrize(
    "draft",
    [
        pytest.param(dated(date(2024, 11, 4), "qr_decoded"), id="the QR gave the date"),
        pytest.param(dated(date(2024, 11, 4), "member_set"), id="a member set the date"),
        pytest.param(dated(date(2024, 11, 4), "owner_stated"), id="the owner stated the date"),
        pytest.param(dated(date(2024, 11, 4), "matched"), id="a match gave the date"),
        pytest.param(dated(date(2026, 11, 4)), id="the day before the upload"),
        pytest.param(dated(date(2026, 12, 11)), id="later in the upload year, which the date range refuses"),
        pytest.param(dated(date(2026, 12, 28), at=NEW_YEAR), id="december uploaded in january"),
        pytest.param(dated(date(2026, 1, 2), at=NEW_YEAR), id="last january, one day short of a year"),
        pytest.param(dated(date(2025, 11, 6)), id="a day that has not come round again"),
        pytest.param(
            dated(date(2024, 2, 29), at=datetime(2025, 2, 27, 15, tzinfo=timezone.utc)),
            id="29 feb before the next one",
        ),
        pytest.param(
            dated(date(2026, 1, 1), at=datetime(2027, 1, 1, 3, 30, tzinfo=timezone.utc)),
            id="23:30 on 31 dic in Santo Domingo is still the old day",
        ),
        pytest.param(replace(dated(date(2024, 11, 4)), uploaded_on=None), id="no source time"),
    ],
)
def test_a_date_is_not_year_checked(draft: DraftStanding) -> None:
    assert year_suggestion(draft.facts, draft.uploaded_on) is None
    assert not year_to_check(draft.facts, draft.uploaded_on)
    assert listo_reason(draft) is None


def test_the_upload_day_turns_at_midnight_in_santo_domingo() -> None:
    assert upload_day(datetime(2027, 1, 1, 3, 59, tzinfo=timezone.utc)) == date(2026, 12, 31)
    assert upload_day(datetime(2027, 1, 1, 4, 0, tzinfo=timezone.utc)) == date(2027, 1, 1)
    assert upload_day(None) is None


def test_a_year_to_check_comes_after_a_missing_fact() -> None:
    draft = dated(date(2024, 11, 4))
    lacking = replace(draft, facts=draft.facts.model_copy(update={"counterparty": Unknown()}))

    assert listo_reason(lacking) == "missing_merchant"
    assert listo_gaps(lacking) == ("missing_merchant", "check_details")


#: Whether a person may accept a record over each reason of the rule.
ACCEPTED_OVER: dict[str, bool] = {
    "not_read": True,
    "check_details": True,
    "several_purchases": True,
    "no_purchase_found": False,
    "duplicate": True,
    "made_out_to_other": True,
    "issued_by_other": True,
    "looks_like_sale": True,
    "looks_like_purchase": True,
    "purchase_only_number": True,
    "credit_note": True,
    "missing_merchant": True,
    "missing_client": True,
    "missing_date": False,
    "missing_amount": False,
    "missing_currency": False,
    "sin_comprobante": True,
    "missing_rnc": True,
    "invalid_rnc": True,
    "missing_ncf": True,
    "invalid_ncf": True,
    "ecf_check_failed": True,
    "missing_itbis": True,
    "review_flag": True,
    "blocked": False,
    "unverified_sender": False,
}


#: A repeat no person settled holds the duplicate gap: its own row of the rule.
HELD_REPEAT = ("duplicate", False)


def test_every_reason_of_the_rule_says_whether_a_person_may_accept_over_it() -> None:
    rows = {(gap.reason, gap.confirmable) for gap in RULE}

    assert rows - {HELD_REPEAT} == set(ACCEPTED_OVER.items())
    assert HELD_REPEAT in rows


@pytest.mark.parametrize("reason", ACCEPTED_OVER)
def test_an_accept_goes_over_a_gap_only_when_it_may_and_names_it(reason: str) -> None:
    over = (reason,) if ACCEPTED_OVER[reason] else ()

    assert refusing((reason,), over, ()) == (reason,)
    assert refusing((reason,), over, (reason,)) == (() if over else (reason,))


def test_an_accept_names_every_gap_it_goes_over() -> None:
    gaps = ("missing_rnc", "missing_ncf", "missing_itbis")

    assert refusing(gaps, gaps, ("missing_rnc", "missing_itbis")) == ("missing_ncf",)
    assert refusing(gaps, gaps, gaps) == ()
    assert refusing(gaps, gaps, (*gaps, "invalid_rnc")) == ()


def test_one_gap_no_person_may_accept_over_refuses_whatever_else_is_named() -> None:
    draft = replace(with_fiscal(rnc=Unknown()), sender="new")
    gaps = listo_gaps(draft)

    assert (gaps, confirmable_gaps(draft)) == (
        ("missing_rnc", "unverified_sender"),
        ("missing_rnc",),
    )
    assert refusing(gaps, confirmable_gaps(draft), gaps) == ("unverified_sender",)


def test_a_draft_with_no_gap_refuses_nothing() -> None:
    assert refusing(listo_gaps(LISTO), confirmable_gaps(LISTO), ()) == ()


@pytest.mark.parametrize(
    "draft",
    [
        pytest.param(replace(LISTO, blockers=("possible_duplicate",)), id="alone"),
        pytest.param(
            replace(LISTO, repeated="open", blockers=("possible_duplicate",)),
            id="with a repeated comprobante",
        ),
    ],
)
def test_a_repeat_no_person_settled_is_never_accepted_over(draft: DraftStanding) -> None:
    assert (listo_gaps(draft), confirmable_gaps(draft)) == (("duplicate",), ())
    assert refusing(listo_gaps(draft), confirmable_gaps(draft), ("duplicate",)) == (
        "duplicate",
    )


def test_a_comprobante_repeated_only_by_open_drafts_may_be_accepted_over() -> None:
    draft = replace(LISTO, repeated="open")

    assert (listo_gaps(draft), confirmable_gaps(draft)) == (("duplicate",), ("duplicate",))


def test_a_comprobante_already_recorded_is_never_accepted_over() -> None:
    draft = replace(LISTO, repeated="recorded")

    assert (listo_gaps(draft), confirmable_gaps(draft)) == (("duplicate",), ())
    assert refusing(listo_gaps(draft), confirmable_gaps(draft), ("duplicate",)) == (
        "duplicate",
    )


@pytest.mark.parametrize(
    ("draft", "gaps"),
    [
        pytest.param(
            replace(LISTO, blockers=("possible_duplicate",)),
            ("duplicate",),
            id="a possible repeat",
        ),
        pytest.param(
            replace(
                LISTO,
                flags=(ReviewFlag(code="rnc_check_digit", field="rnc", confirm=True),),
            ),
            ("invalid_rnc",),
            id="an RNC check digit",
        ),
        pytest.param(
            replace(
                LISTO,
                flags=(ReviewFlag(code="ncf_malformed", field="ncf", confirm=True),),
            ),
            ("invalid_ncf",),
            id="a malformed NCF",
        ),
        pytest.param(
            replace(
                LISTO,
                blockers=("possible_duplicate", "business_questions_unresolved"),
                flags=(
                    ReviewFlag(code="rnc_check_digit", field="rnc", confirm=True),
                    ReviewFlag(code="itbis_high", field="itbis", confirm=False),
                ),
            ),
            ("duplicate", "invalid_rnc", "review_flag", "blocked"),
            id="each with another problem beside it",
        ),
    ],
)
def test_one_problem_is_one_gap(draft: DraftStanding, gaps: tuple[str, ...]) -> None:
    assert listo_gaps(draft) == gaps
    assert listo_reason(draft) == gaps[0]
