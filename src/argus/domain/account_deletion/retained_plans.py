"""Preserve authorized revisions when erasing an identity in retained plans."""

from datetime import timedelta
from typing import Any

from argus.domain.owner_scope import PERSONAL
from argus.domain.planning import goal_projection, shared_claims, storage
from argus.domain.recording import canonical_groups
from argus.domain.recording.errors import AccountNotFound
from argus.domain.recording.money_postgres import load_owner, owner_lock
from argus.domain.recording.money_reads import activity_in_currency, render_activity
from argus.domain.recording.spending import spending

TABLES = {
    "budget": ("financial_budgets", "budgets", "budget_id"),
    "bill": ("financial_expectations", "expectations", "expectation_id"),
    "goal": ("financial_goals", "goals", "goal_id"),
    "debt": ("financial_debt_plans", "debts", "debt_plan_id"),
}


def table(kind: str) -> tuple[str, str, str]:
    if kind not in TABLES:
        raise AccountNotFound()
    return TABLES[kind]


def definition(c: Any, kind: str, identifier: str, owner: str, revision=None) -> dict:
    name, _, __ = table(kind)
    if revision is None:
        row = c.execute(
            f"select body from public.{name} where id=%s and user_id=%s",
            (identifier, owner),
        ).fetchone()
    else:
        row = c.execute(
            "select body from public.financial_plan_definition_revisions where kind=%s and definition_id=%s and owner_id=%s and revision=%s",
            (kind, identifier, owner, revision),
        ).fetchone()
    if not row or kind == "bill" and row[0]["kind"] != "bill":
        raise AccountNotFound()
    return row[0]


def _active_binding(
    c: Any, hid: str, owner: str, mid: str, kind: str, identifier: str
) -> dict:
    row = c.execute(
        "select id from public.household_plan_bindings where household_id=%s "
        "and owner_user_id=%s and owner_membership_id=%s and kind=%s and definition_id=%s "
        "and revoked_at is null and departed_at is null order by first_shared_revision desc,id limit 1",
        (hid, owner, mid, kind, identifier),
    ).fetchone()
    if row is None:
        raise AccountNotFound()
    return dict(id=str(row[0]), kind=kind, definition_id=identifier, departed_at=None)


def members(c: Any, hid: str) -> dict[str, dict]:
    return {
        str(mid): dict(user_id=str(uid), active=left is None)
        for mid, uid, left in c.execute(
            "select id,user_id,left_at from public.household_members where household_id=%s order by joined_at,id",
            (hid,),
        ).fetchall()
    }


def _retained_links(connection: Any, user_id: str) -> list[dict[str, Any]]:
    """Current canonical consent supplies internal claim dependencies only."""
    return [
        dict(
            claim_id=str(cid),
            activity_owner_id=str(activity_owner),
            occurrence_id=str(oid) if oid else None,
            activity_id=str(aid),
            expectation_id=str(eid) if eid else None,
            goal_id=str(gid) if gid else None,
            debt_plan_id=str(did) if did else None,
            snapshot=snapshot,
            attribution=attribution,
            purpose=purpose,
            released=released is not None,
            retained=ended is not None,
            retained_applied=applied,
        )
        for cid, oid, activity_owner, aid, eid, gid, did, snapshot, attribution, purpose, released, ended, applied in connection.execute(
            "select l.claim_id,l.occurrence_id,l.activity_owner_id,l.activity_id,l.expectation_id,l.goal_id,l.debt_plan_id,l.snapshot,l.attribution,l.purpose,l.released_at,r.membership_ended_at,r.last_applied_minor "
            "from public.financial_plan_links l join public.household_plan_bindings b on b.id=l.binding_id "
            "left join public.household_plan_archived_claims r on r.binding_id=l.binding_id and r.claim_id=l.claim_id "
            "where l.user_id=%s and b.departed_at is null and b.revoked_at is null",
            (user_id,),
        ).fetchall()
    ]


def _claims(c, b):
    result = {}
    for (
        cid,
        oid,
        activity_owner,
        aid,
        revision,
        snapshot,
        accepted,
        mid,
        purpose,
        released,
    ) in c.execute(
        "select claim_id,occurrence_id,activity_owner_id,activity_id,activity_revision,snapshot,attribution,contributor_membership_id,purpose,released_at from public.financial_plan_links where binding_id=%s order by claim_id",
        (b["id"],),
    ).fetchall():
        result[str(cid)] = dict(
            occurrence_id=str(oid) if oid else None,
            activity_owner_id=str(activity_owner),
            activity_id=str(aid),
            activity_revision=revision,
            snapshot=snapshot,
            attribution=accepted,
            contributor_mid=str(mid),
            purpose=purpose,
            released=released is not None,
            **{table(b["kind"])[2]: b["definition_id"]},
        )
    return result


def _activities(c, b, canonical, claimed):
    actual = {
        aid: render_activity(aid, canonical.history[aid], revision)
        for aid, revision in canonical.current.items()
    }
    frozen = c.execute(
        "select claim_id,activity_id,activity_revision,released,membership_ended_at,last_applied_minor from public.household_plan_archived_claims where binding_id=%s",
        (b["id"],),
    ).fetchall()
    roots = set()
    for cid, aid, _, released, ended, applied in frozen:
        key = str(cid)
        if key not in claimed:
            continue
        claimed[key] = claimed[key] | dict(
            released=released, retained=ended is not None, retained_applied=applied
        )
        roots.add(str(aid))
    retained = {}
    for aid, revision in c.execute(
        "select activity_id,activity_revision from public.household_plan_archived_activities where binding_id=%s",
        (b["id"],),
    ).fetchall():
        history = canonical.history.get(str(aid), {})
        if revision not in history:
            raise AccountNotFound()
        retained[str(aid)] = render_activity(str(aid), history, revision)
    for cid, aid, revision, _, __, ___ in frozen:
        history = canonical.history.get(str(aid), {})
        if str(cid) not in claimed:
            continue
        if revision not in history:
            raise AccountNotFound()
        retained[str(aid)] = render_activity(str(aid), history, revision)
    if b["departed_at"]:
        actual = retained
    else:
        # Only the ended contributor's original/dependencies are clipped. Other
        # current contributions remain live; later private refunds/returns do not.
        actual = {
            aid: entry
            for aid, entry in actual.items()
            if aid not in roots
            and entry["purchase_activity_id"] not in roots
            and entry["reversal_of_activity_id"] not in roots
        } | retained
    return actual


def _pool_facts(c, repository, owner):
    state = storage.load(c, owner)
    storage.attach_activity_context(
        c, owner, repository, state, _retained_links(c, owner)
    )
    records = load_owner(repository, c, owner, scope=PERSONAL)
    amounts, _, __ = goal_projection.pool_assignments(state, records)
    return goal_projection.pool_facts(state, records, amounts)


def _applied(c, repository, b, body, canonical, claimed, actual, pools):
    values = {}
    for cid, link in claimed.items():
        entry = actual.get(link["activity_id"])
        accepted = link["attribution"]
        in_plan_currency = bool(entry and activity_in_currency(entry, body["currency"]))
        valid = bool(
            in_plan_currency
            and entry["kind"] == accepted["kind"]
            and {(leg["role"], leg["account_id"]) for leg in entry["legs"]}
            == {tuple(leg) for leg in accepted["legs"]}
        )
        applied = None
        if link["released"]:
            applied = 0
        elif valid:
            purpose = link["purpose"]
            value = shared_claims.credit(
                entry, accepted, purpose, actual, canonical.records
            )
            if purpose == "goal_saving":
                owner, aid = (
                    accepted["destination_owner_id"],
                    accepted["destination_account_id"],
                )
                if (
                    owner not in pools
                    and not b["departed_at"]
                    and not link.get("retained")
                ):
                    pools[owner] = _pool_facts(c, repository, owner)
                if (
                    value is not None
                    and not link.get("retained")
                    and pools.get(owner, {}).get(aid, {}).get("state") == "backed"
                ):
                    applied = value
            elif purpose in {"debt_payment", "bill_payment", "funding"}:
                applied = value
            else:
                relevant = [
                    entry,
                    *[
                        a
                        for a in actual.values()
                        if a["purchase_activity_id"] == entry["activity_id"]
                        or a["reversal_of_activity_id"] == entry["activity_id"]
                    ],
                ]
                applied = spending(
                    relevant,
                    currency=body["currency"],
                    start=entry["occurred_at"] - timedelta(days=36600),
                    end=entry["occurred_at"] + timedelta(days=36600),
                ).net
        values[cid] = applied
    return values


def _allocation_values(c, b, repository, pools):
    if b["kind"] != "goal":
        return {}
    rows = c.execute(
        "select r.id,r.account_owner_id,r.account_id,r.unlinked_minor,a.membership_ended_at "
        "from public.financial_goal_allocations r left join public.household_plan_archived_allocations a "
        "on a.binding_id=r.binding_id and a.allocation_id=r.id and a.revision=r.revision "
        "where r.binding_id=%s order by r.id",
        (b["id"],),
    ).fetchall()
    result = {}
    for identifier, owner, aid, amount, ended in rows:
        owner, aid = str(owner), str(aid)
        if owner not in pools and ended is None:
            pools[owner] = _pool_facts(c, repository, owner)
        facts = pools.get(owner, {})
        result[str(identifier)] = (
            amount
            if amount == 0
            or ended is None
            and facts.get(aid, {}).get("state") == "backed"
            else None
        )
    return result


def _selected_budget_facts(b, body, claimed, actual):
    selected = {}
    claim_ids = {
        leg["activity_id"]
        for leg in claimed.values()
        if not leg["released"] and leg["purpose"] == "spending"
    }
    for item in actual.values():
        original_item = actual.get(item["purchase_activity_id"]) or actual.get(
            item["reversal_of_activity_id"]
        )
        public_scope = (
            b["publish_budget_scope"]
            and (original_item or item)["legs"][0]["account_id"] in body["account_ids"]
        )
        explicit = (
            item["activity_id"] in claim_ids
            or original_item is not None
            and original_item["activity_id"] in claim_ids
        )
        if public_scope or explicit:
            selected[item["activity_id"]] = item
    return selected


def retain_membership(c, hid, user_id, now, repository):
    people = members(c, hid)
    mid = next(
        (m for m, p in people.items() if p["user_id"] == user_id and p["active"]), None
    )
    if mid is None:
        return
    bindings = c.execute(
        """select b.owner_user_id,b.owner_membership_id,b.kind,b.definition_id
        from public.household_plan_bindings b where b.household_id=%s
        and b.owner_user_id<>%s and b.departed_at is null and b.revoked_at is null
        and (exists(select 1 from public.financial_plan_links l where l.binding_id=b.id and l.contributor_membership_id=%s)
        or exists(select 1 from public.financial_goal_allocations a where a.binding_id=b.id and a.contributor_membership_id=%s))
        order by b.id""",
        (hid, user_id, mid, mid),
    ).fetchall()
    if not bindings:
        return
    owners = canonical_groups.owner_closure(c, {p["user_id"] for p in people.values()})
    for owner in owners:
        owner_lock(c, owner)
    c.execute(
        "select id from public.financial_accounts where user_id=any(%s::uuid[]) order by id for update",
        (owners,),
    ).fetchall()
    canonical = canonical_groups.load(repository, c, owners, scope=PERSONAL)
    for owner, owner_mid, kind, did in bindings:
        b = _active_binding(c, hid, str(owner), str(owner_mid), kind, str(did))
        body = definition(c, kind, str(did), str(owner))
        claimed = _claims(c, b)
        actual = _activities(c, b, canonical, claimed)
        pools = {}
        applied = _applied(c, repository, b, body, canonical, claimed, actual, pools)
        for cid, link in claimed.items():
            if link["contributor_mid"] != mid:
                continue
            aid = link["activity_id"]
            revision = canonical.current.get(aid)
            if revision is None:
                # No historical fallback may substitute an obsolete original.
                raise AccountNotFound()
            c.execute(
                """insert into public.household_plan_archived_claims
                (binding_id,claim_id,activity_id,activity_owner_id,activity_revision,released,membership_ended_at,last_applied_minor)
                values(%s,%s,%s,%s,%s,%s,%s,%s) on conflict(binding_id,claim_id) do nothing""",
                (
                    b["id"],
                    cid,
                    aid,
                    link["activity_owner_id"],
                    revision,
                    link["released"],
                    now,
                    applied[cid],
                ),
            )
            # Refunds/returns are part of the same authorized original. Capturing
            # their exact revisions also prevents a later private return leaking.
            related = {aid} | {
                key
                for key, entry in actual.items()
                if entry["purchase_activity_id"] == aid
                or entry["reversal_of_activity_id"] == aid
            }
            for key in sorted(related):
                c.execute(
                    "insert into public.household_plan_archived_activities values(%s,%s,%s,%s) on conflict(binding_id,activity_id) do nothing",
                    (b["id"], key, canonical.owners[key], actual[key]["revision"]),
                )
        support = _allocation_values(c, b, repository, pools)
        for aid, revision in c.execute(
            "select id,revision from public.financial_goal_allocations where binding_id=%s and contributor_membership_id=%s",
            (b["id"], mid),
        ).fetchall():
            c.execute(
                """insert into public.household_plan_archived_allocations
                (binding_id,allocation_id,revision,membership_ended_at,last_supported_minor,owner_archived)
                values(%s,%s,%s,%s,%s,false) on conflict(binding_id,allocation_id,revision) do nothing""",
                (b["id"], aid, revision, now, support[str(aid)]),
            )


def archive_owner(c: Any, hid: str, user_id: str, now: Any, repository: Any) -> None:
    rows = c.execute(
        "select id,kind,definition_id,publish_budget_scope from public.household_plan_bindings where household_id=%s and owner_user_id=%s and revoked_at is null and departed_at is null order by id",
        (hid, user_id),
    ).fetchall()
    if not rows:
        return
    owners = canonical_groups.owner_closure(
        c,
        {
            str(uid)
            for (uid,) in c.execute(
                "select user_id from public.household_members where household_id=%s",
                (hid,),
            ).fetchall()
        },
    )
    for owner in owners:
        owner_lock(c, owner)
    c.execute(
        "select id from public.financial_accounts where user_id=any(%s::uuid[]) order by id for update",
        (owners,),
    ).fetchall()
    canonical = canonical_groups.load(repository, c, owners, scope=PERSONAL)
    for bid, kind, did, publish in rows:
        body = definition(c, kind, str(did), user_id)
        b = dict(
            id=str(bid),
            kind=kind,
            definition_id=str(did),
            publish_budget_scope=publish,
            departed_at=None,
        )
        claimed = _claims(c, b)
        actual = _activities(c, b, canonical, claimed)
        activity_ids = {link["activity_id"] for link in claimed.values()}
        activity_ids.update(
            aid
            for aid, item in actual.items()
            if item["purchase_activity_id"] in activity_ids
            or item["reversal_of_activity_id"] in activity_ids
        )
        if kind == "budget":
            activity_ids.update(_selected_budget_facts(b, body, claimed, actual))
        for aid in sorted(activity_ids):
            if aid in canonical.current:
                owner = c.execute(
                    "select user_id from public.financial_activity_groups where id=%s",
                    (aid,),
                ).fetchone()[0]
                c.execute(
                    "insert into public.household_plan_archived_activities values(%s,%s,%s,%s) on conflict(binding_id,activity_id) do nothing",
                    (bid, aid, owner, actual[aid]["revision"]),
                )
        c.execute(
            "update public.household_plan_bindings set departed_at=%s,retained_revision=%s where id=%s",
            (now, body["version"], bid),
        )
        c.execute(
            """insert into public.household_plan_archived_claims
            (binding_id,claim_id,activity_id,activity_owner_id,activity_revision,released)
            select l.binding_id,l.claim_id,g.id,g.user_id,g.current_revision,l.released_at is not null
            from public.financial_plan_links l join public.financial_activity_groups g
            on g.id=l.activity_id and g.user_id=l.activity_owner_id where l.binding_id=%s on conflict(binding_id,claim_id) do nothing""",
            (bid,),
        )
        c.execute(
            "insert into public.household_plan_archived_allocations(binding_id,allocation_id,revision) "
            "select binding_id,id,revision from public.financial_goal_allocations where binding_id=%s "
            "on conflict(binding_id,allocation_id,revision) do update set owner_archived=true",
            (bid,),
        )
