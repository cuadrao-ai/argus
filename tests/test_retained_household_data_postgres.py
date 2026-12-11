"""Keep Personal reads and data boundaries covered with historical Household rows."""

import json
from datetime import timedelta

import pytest
from argus.domain.financial_search import search
from argus.domain.household.errors import HouseholdNotFound
from argus.domain.owner_scope import PERSONAL
from argus.domain.planning import storage
from argus.domain.planning.budgets import BudgetService
from argus.domain.planning.debts import DebtService
from argus.domain.planning.goal_schemas import AllocationWrite, GoalCreate, GoalEdit
from argus.domain.planning.goals import GoalService
from argus.domain.planning.schemas import SelectionWrite
from argus.domain.planning.service import PlanService
from argus.domain.recording.errors import AccountNotFound
from argus.domain.recording.money_schemas import MoneyRequest
from argus.domain.recording.money_service import MoneyService
from argus.domain.recording.service import FinancialAccountService

from tests.household import planning_schemas as wire
from tests.household.financial_fixtures import DSN, NOW, account, key, setup, share
from tests.household.financial_fixtures import command as household_command
from tests.household.financial_fixtures import lane as lane  # noqa: F401 - fixture
from tests.household.shared_plan_fixtures import (
    command,
    create,
    leave,
    money,
    request,
    scene,
)

pytestmark = pytest.mark.skipif(not DSN, reason="Disposable PostgreSQL required")


def _planner(s):
    return PlanService(FinancialAccountService(s["records"], clock=lambda: NOW))


def _personal_write(s, actor, body, activity_id=None):
    service = MoneyService(_planner(s).accounts)
    preview = service.preview(
        user_id=actor, request=body, activity_id=activity_id, scope=PERSONAL
    )
    assert preview["ready"]
    return service.write(
        user_id=actor,
        request=MoneyRequest.model_validate(
            preview["reviewed_request"] | {"preview_token": preview["preview_token"]}
        ),
        activity_id=activity_id,
        idempotency_key=key(),
        scope=PERSONAL,
    )


def _seed_legacy_correction(s, p, cid, activity, purpose):
    body = command(
        s, s["b"], p, wire.ContributionRecord, activity=activity, purpose=purpose
    )
    args = (s["b"], s["hid"], p["ref"]["kind"], str(p["ref"]["id"]))
    review = s["plans"].money(*args, body, cid=cid)["money"]
    assert review["ready"]
    return s["plans"].money(
        *args,
        body.model_copy(
            update={
                "activity": MoneyRequest.model_validate(
                    review["reviewed_request"]
                    | {"preview_token": review["preview_token"]}
                )
            }
        ),
        key(),
        cid=cid,
    )["plan"]


def _personal_view(s):
    planner = _planner(s)
    state, _ = storage.read(s["records"], s["a"])
    planner.selection(
        s["a"],
        SelectionWrite(
            expected_version=state["selection"]["version"],
            account_ids=[s["aa"]],
            time_zone="UTC",
        ),
        key(),
    )
    return planner.read(s["a"], end=NOW.date())


@pytest.mark.parametrize("kind", ["bill", "goal", "debt"])
def test_private_contributor_original_reduces_personal_current_obligation(lane, kind):  # noqa: F811
    s = scene(lane)
    if kind == "debt":
        s["loan"] = account(s["records"], s["a"], amount=-1000, kind="other_debt")
    p = create(s, kind)
    oid = p["occurrences"][0]["id"]
    marker = "PRIVATE-CONTRIBUTOR-" + key()
    if kind == "debt":
        share(s["households"], s["a"], s["hid"], s["loan"], s["bmid"], "edit")
    destination = s["bd"] if kind == "goal" else s["loan"] if kind == "debt" else None
    activity = request(
        "transfer" if kind == "goal" else "debt_payment" if kind == "debt" else "expense",
        s["ba"],
        "30",
        destination,
        note=marker,
        **(dict(principal="30", interest="0", fees="0") if kind == "debt" else {}),
    )
    purpose = dict(bill="bill_payment", goal="goal_saving", debt="debt_payment")[kind]
    saved, _ = money(s, s["b"], p, activity, purpose, oid)
    claim = saved["plan"]["contributions"][0]
    personal = _personal_view(s)
    occurrence = next(o for o in personal["occurrences"] if o["id"] == oid)
    assert occurrence["remaining_minor"] == 7000
    assert occurrence["status"] == "planned" and occurrence["activity_id"] is None
    currency = personal["currencies"][0]
    assert currency["ending_minor"] == "93000"
    assert currency["transfer_effect_minor"] == ("-7000" if kind == "goal" else "0")
    assert currency["expected_bills_minor"] == ("0" if kind == "goal" else "7000")
    encoded = json.dumps(personal, default=str)
    assert all(secret not in encoded for secret in (s["ba"], s["bd"], marker))
    found = search(_planner(s).accounts, s["a"], q=marker)
    assert found.items == [] and found.next_cursor is None
    # Read and write projections must share the same resolver, including current correction.
    _seed_legacy_correction(
        s,
        p,
        claim["id"],
        activity.model_copy(
            update={
                "amount": "20",
                "expected_revision": 1,
                "reason": "Receipt correction",
                **(dict(principal="20") if kind == "debt" else {}),
            }
        ),
        purpose,
    )
    personal = _personal_view(s)
    assert (
        next(o for o in personal["occurrences"] if o["id"] == oid)["remaining_minor"]
        == 8000
    )
    assert personal["currencies"][0]["ending_minor"] == "92000"
    assert all(
        secret not in json.dumps(personal, default=str)
        for secret in (s["ba"], s["bd"], marker)
    )


def test_shared_budget_consent_never_becomes_personal_owned_spending(lane):  # noqa: F811
    s = scene(lane)
    p = create(s, "budget")
    money(s, s["b"], p, request("expense", s["ba"], "30"), "spending")
    home = BudgetService(_planner(s)).home(s["a"], NOW.strftime("%Y-%m"), "UTC")
    assert home["currencies"][0]["net_spending_minor"] == "0"
    assert s["ba"] not in json.dumps(_personal_view(s), default=str)


def test_departure_drops_live_personal_claim_and_owner_seed(lane):  # noqa: F811
    s = scene(lane)
    p = create(s, "bill")
    money(
        s,
        s["b"],
        p,
        request("expense", s["ba"], "30"),
        "bill_payment",
        p["occurrences"][0]["id"],
    )
    household_command(
        s["households"],
        s["a"],
        "transfer",
        lambda: s["households"].transfer_admin(
            user_id=s["a"], household_id=s["hid"], new_admin_user_id=s["b"]
        ),
        s["hid"],
    )
    leave(s, s["a"])
    state, accounts = storage.read(s["records"], s["a"])
    assert state["_shared_links"] == []
    assert s["b"] not in {a.account.user_id for a in accounts.canonical.records}


def test_private_goal_backing_is_unknown_without_exposing_partial_private_balance(lane):  # noqa: F811
    s = scene(lane)
    p = create(s, "goal")
    oid = p["occurrences"][0]["id"]
    money(s, s["b"], p, request("transfer", s["ba"], "30", s["bd"]), "goal_saving", oid)
    # Destination balance falls to ten, below the consented thirty claim.
    # Shared credit must become unknown, never the hidden min(balance, claim).
    _personal_write(
        s, s["b"], request("expense", s["bd"], "1020", note="PRIVATE BACKING")
    )
    result = _personal_view(s)
    occurrence = next(o for o in result["occurrences"] if o["id"] == oid)
    assert (
        occurrence["remaining_minor"] is None and occurrence["status"] == "needs_review"
    )
    assert result["goals"][0]["projected_minor"] is None
    assert all(
        secret not in json.dumps(result, default=str)
        for secret in (s["ba"], s["bd"], "PRIVATE BACKING")
    )


@pytest.mark.parametrize("kind", ["budget", "bill", "goal", "debt"])
def test_departed_contributors_private_corrections_do_not_change_personal_reads(
    lane,  # noqa: F811
    kind,
):
    s = scene(lane)
    p = create(s, kind)
    oid = p["occurrences"][0]["id"] if kind != "budget" else None
    if kind == "debt":
        share(s["households"], s["a"], s["hid"], s["loan"], s["bmid"], "edit")
    activity = request(
        "transfer" if kind == "goal" else "debt_payment" if kind == "debt" else "expense",
        s["ba"],
        "30",
        s["bd"] if kind == "goal" else s["loan"] if kind == "debt" else None,
        note="SYNTHETIC BEFORE LEAVE",
        **(dict(principal="26", interest="3", fees="1") if kind == "debt" else {}),
    )
    purpose = dict(
        budget="spending", bill="bill_payment", goal="goal_saving", debt="debt_payment"
    )[kind]
    saved, _ = money(s, s["b"], p, activity, purpose, oid)
    leave(s, s["b"])
    before = _personal_view(s)
    before_search = search(_planner(s).accounts, s["a"]).model_dump(mode="json")
    if kind == "debt":
        _personal_write(
            s, s["b"], request("expense", s["ba"], "800", note="SYNTHETIC AFTER LEAVE")
        )
    else:
        original = saved["plan"]["contributions"][0]["original"]
        _personal_write(
            s,
            s["b"],
            activity.model_copy(
                update={
                    "amount": "90",
                    "expected_revision": 1,
                    "reason": "SYNTHETIC AFTER LEAVE",
                }
            ),
            activity_id=original["activity_id"],
        )
    assert _planner(s).read(s["a"], end=NOW.date()) == before
    assert search(_planner(s).accounts, s["a"]).model_dump(mode="json") == before_search
    if oid is not None:
        row = next(o for o in before["occurrences"] if o["id"] == oid)
        assert row["remaining_minor"] == (None if kind == "goal" else 7000)
    assert all(
        value not in json.dumps(before, default=str)
        for value in (s["ba"], s["bd"], "SYNTHETIC AFTER LEAVE")
    )


@pytest.mark.parametrize("kind", ["transfer", "card_payment", "debt_payment"])
def test_retained_cross_owner_activity_keeps_personal_funding_private(lane, kind):  # noqa: F811
    s = scene(lane)
    if kind == "transfer":
        p = create(s, "goal")
        dest = s["ad"]
        purpose = "goal_saving"
    else:
        if kind == "card_payment":
            s["loan"] = account(s["records"], s["a"], kind="credit_card")
        p = create(s, "debt")
        dest = s["loan"]
        purpose = "debt_payment"
    share(s["households"], s["a"], s["hid"], dest, s["bmid"], "edit")
    marker = "PRIVATE-B-FUNDING-" + key()
    body = request(
        kind,
        s["ba"],
        "20",
        dest,
        note=marker,
        **(
            dict(principal="16", interest="3", fees="1") if kind == "debt_payment" else {}
        ),
    )
    saved, _ = money(s, s["b"], p, body, purpose, p["occurrences"][0]["id"])
    contribution = saved["plan"]["contributions"][0]
    original = MoneyService(_planner(s).accounts)
    aid = contribution["original"]["activity_id"]
    destination = original.detail(user_id=s["a"], activity_id=aid, scope=PERSONAL)
    assert destination["amount_minor"] is None
    assert destination["principal_minor"] is None
    assert [leg["account_id"] for leg in destination["legs"]] == [dest]
    encoded = json.dumps(
        [
            destination,
            original.history(user_id=s["a"], activity_id=aid, scope=PERSONAL),
            _planner(s).read(s["a"]),
        ],
        default=str,
    )
    assert s["ba"] not in encoded and marker not in encoded
    with s["records"]._pool.connection() as c, c.transaction(force_rollback=True):
        rows = c.execute(
            "select record_owner_id,role from financial_activity_memberships where activity_id=%s and activity_revision=1 order by role",
            (aid,),
        ).fetchall()
        assert [(str(owner), role) for owner, role in rows] == [
            (s["a"], "destination"),
            (s["b"], "source"),
        ]
        ids = [
            row[0]
            for row in c.execute(
                "select record_id from financial_activity_memberships where activity_id=%s",
                (aid,),
            ).fetchall()
        ]
        c.execute("set local role authenticated")
        c.execute(
            "select set_config('request.jwt.claims',%s,true)",
            (json.dumps(dict(sub=s["a"], role="authenticated")),),
        )
        raw = c.execute(
            "select r.account_id,rr.details,rr.reason from financial_records r join financial_record_revisions rr on rr.record_id=r.id and rr.user_id=r.user_id where r.id=any(%s::uuid[])",
            (ids,),
        ).fetchall()
        assert len(raw) == 1 and str(raw[0][0]) == dest
        raw_encoded = json.dumps(raw, default=str)
        assert s["ba"] not in raw_encoded and marker not in raw_encoded
    # Personal writers retain their same-owner boundary.
    with pytest.raises((AccountNotFound, HouseholdNotFound)):
        original.preview(user_id=s["a"], request=body, scope=PERSONAL)
    # Source-only Personal spending keeps the full loan cost, never destination principal.
    for actor, expected in [
        (s["a"], "0"),
        (s["b"], "400" if kind == "debt_payment" else "0"),
    ]:
        home = BudgetService(_planner(s)).home(actor, NOW.strftime("%Y-%m"), "UTC")
        dop = next((c for c in home["currencies"] if c["currency"] == "DOP"), None)
        assert dop is not None
        assert str(dop["net_spending_minor"]) == expected
    # Unrelated Personal write preserves full canonical groups and shared claim currentness.
    private = GoalService(_planner(s)).create(
        s["b"], GoalCreate(name="Private side goal", currency="DOP", target="10"), key()
    )
    assert private["goal"]["supported_minor"] == "0"


def test_personal_goal_edit_preserves_historical_shared_allocation(lane):  # noqa: F811
    s = scene(lane)
    p = create(s, "goal")
    goals = GoalService(_planner(s))
    private = goals.create(
        s["b"],
        GoalCreate(
            name="PRIVATE-OTHER-GOAL",
            currency="DOP",
            target="2000",
            destination_account_id=s["bd"],
        ),
        key(),
    )["goal"]["goal"]
    version = (
        s["records"]
        .get_account(user_id=s["b"], account_id=s["bd"], scope=PERSONAL)
        .account.version
    )
    goals.allocate(
        s["b"],
        AllocationWrite(
            changes=[
                dict(
                    goal_id=private["id"],
                    expected_version=private["version"],
                    account_id=s["bd"],
                    amount="800",
                )
            ],
            expected_account_versions={s["bd"]: version},
        ),
        key(),
    )
    # One actual account pool: 800 Personal + 150 explicitly shared = 950 of 1000.
    allocated = s["plans"].allocate(
        s["b"],
        s["hid"],
        "goal",
        str(p["ref"]["id"]),
        command(
            s,
            s["b"],
            p,
            wire.AllocationWrite,
            account_id=s["bd"],
            amount="150",
            expected_account_versions={s["bd"]: version},
        ),
        key(),
    )["plan"]
    allocation_id = allocated["allocations"][0]["id"]
    # Personal unrelated definition update cannot recreate or privatize shared rows.
    current = goals.get(s["b"], private["id"])["goal"]
    goals.edit(
        s["b"],
        private["id"],
        GoalEdit(expected_version=current["version"], name="PRIVATE-RENAMED"),
        key(),
    )
    with s["records"]._pool.connection() as c:
        assert c.execute(
            "select unlinked_minor from public.financial_goal_allocations where id=%s",
            (allocation_id,),
        ).fetchone() == (15000,)
    state, _ = storage.read(s["records"], s["b"])
    assert str(p["ref"]["id"]) not in state["goals"]
    assert state["links"] == {}


@pytest.mark.parametrize("kind", ["bill", "goal", "debt"])
def test_personal_effective_date_uses_historical_fulfillment(lane, kind):  # noqa: F811
    s = scene(lane)
    p = create(s, kind)
    oid = p["occurrences"][0]["id"]
    activity = request(
        "transfer" if kind == "goal" else "debt_payment" if kind == "debt" else "expense",
        s["aa"],
        "100",
        s["ad"] if kind == "goal" else s["loan"] if kind == "debt" else None,
        **(dict(principal="100", interest="0", fees="0") if kind == "debt" else {}),
    )
    money(
        s,
        s["a"],
        p,
        activity,
        dict(bill="bill_payment", goal="goal_saving", debt="debt_payment")[kind],
        oid,
    )
    tomorrow = NOW.date() + timedelta(days=1)
    identifier = str(p["ref"]["id"])
    planner = _planner(s)
    personal_definition = (
        planner.get(s["a"], identifier)
        if kind == "bill"
        else GoalService(planner).get(s["a"], identifier)["goal"]
        if kind == "goal"
        else DebtService(planner).get(s["a"], identifier)["debt"]
    )
    assert personal_definition["earliest_effective_date"] == tomorrow.isoformat()


def test_old_household_grant_does_not_allow_client_to_read_the_account(lane):  # noqa: F811
    service, records, (owner, member, _) = lane
    hid, mid, _ = setup(lane)
    aid = account(records, owner)
    share(service, owner, hid, aid, mid, "edit")
    with records._pool.connection() as db, db.transaction(force_rollback=True):
        db.execute("set local role authenticated")
        db.execute(
            "select set_config('request.jwt.claims',%s,true)",
            (
                json.dumps(
                    {"sub": member, "role": "authenticated", "is_anonymous": False}
                ),
            ),
        )
        assert db.execute(
            "select count(*) from public.financial_accounts where id=%s", (aid,)
        ).fetchone() == (0,)
