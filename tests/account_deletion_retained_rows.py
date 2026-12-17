"""Stored legacy rows needed to prove the surviving account-erasure path."""

import uuid


def seed_retained_group(connection, owner, name="Retained fixture") -> tuple[str, str]:
    group = connection.execute(
        "insert into public.households (name, created_by, admin_user_id) values (%s,%s,%s) returning id",
        (name, owner, owner),
    ).fetchone()[0]
    return str(group), add_retained_member(connection, group, owner, "Alice")


def add_retained_member(connection, group, user, name="Member") -> str:
    return str(
        connection.execute(
            "insert into public.household_members (household_id,user_id,display_name) values (%s,%s,%s) returning id",
            (group, user, name),
        ).fetchone()[0]
    )


def seed_retired_invite(connection, group, owner, now, *, token_hash, digest) -> str:
    from datetime import timedelta

    iid = connection.execute(
        "insert into public.household_invitations (household_id,created_by,token_hash,created_at,expires_at) "
        "values (%s,%s,%s,%s,%s) returning id",
        (group, owner, token_hash, now, now + timedelta(days=7)),
    ).fetchone()[0]
    connection.execute(
        "insert into argus_private.invite_code_digests (digest,household_invitation_id) values(%s,%s)",
        (digest, iid),
    )
    return str(iid)


def seed_grant(
    db, group, account_id, owner, owner_member, receiver_member, permission="edit"
):
    db.execute(
        "insert into public.household_account_grants "
        "(household_id,account_id,owner_user_id,owner_membership_id,recipient_membership_id,permission) "
        "values (%s,%s,%s,%s,%s,%s)",
        (group, account_id, owner, owner_member, receiver_member, permission),
    )


def _frozen_schedule(schedule: dict) -> dict:
    """Schedule JSON frozen from the deleted planning Schedule.model_dump shape."""

    return {
        "cadence": schedule["cadence"],
        "start_date": schedule["start_date"],
        "end_date": schedule.get("end_date"),
        "month_days": list(schedule.get("month_days") or []),
    }


def _frozen_plan_body(kind: str, fields: dict, debt_currency=None) -> dict:
    """Plan body JSON frozen from the deleted planning create builders (2026-12-17)."""

    from uuid import uuid4

    from argus.domain.recording.currency import normalize_currency, parse_minor_units

    fields = dict(fields)
    if kind != "bill":
        fields.pop("kind", None)
    if kind == "budget":
        currency = normalize_currency(fields["currency"])
        return {
            "name": fields["name"].strip(),
            "currency": currency,
            "month": fields["month"],
            "account_ids": sorted(fields["account_ids"]),
            "category_ids": sorted(fields["category_ids"]),
            "include_uncategorized": fields["include_uncategorized"],
            "id": str(uuid4()),
            "version": 1,
            "archived": False,
            "limit_minor": parse_minor_units(fields["limit"], currency),
        }
    if kind == "bill":
        currency = normalize_currency(fields["currency"])
        account_id = str(fields["account_id"]) if fields.get("account_id") else None
        return {
            "id": str(uuid4()),
            "version": 1,
            "kind": fields["kind"],
            "title": fields["title"],
            "currency": currency,
            "amount_minor": parse_minor_units(fields["amount"], currency),
            "archived": False,
            "segments": [
                {
                    "id": str(uuid4()),
                    "account_id": account_id,
                    "schedule": _frozen_schedule(fields["schedule"]),
                    "until": None,
                }
            ],
        }
    if kind == "goal":
        currency = normalize_currency(fields["currency"])
        destination = (
            str(fields["destination_account_id"])
            if fields.get("destination_account_id")
            else None
        )
        body = {
            "name": fields["name"],
            "currency": currency,
            "target_date": fields.get("target_date"),
            "destination_account_id": destination,
            "id": str(uuid4()),
            "version": 1,
            "archived": False,
            "segments": [],
            "target_minor": parse_minor_units(fields["target"], currency),
        }
        plan = fields.get("contribution_plan")
        if plan:
            body["segments"].append(
                {
                    "id": str(uuid4()),
                    "source_account_id": str(plan["source_account_id"]),
                    "destination_account_id": destination,
                    "amount_minor": parse_minor_units(plan["amount"], currency),
                    "schedule": _frozen_schedule(plan["schedule"]),
                    "until": None,
                }
            )
        return body
    if kind == "debt":
        if debt_currency is None:
            raise ValueError("debt_currency")
        currency = normalize_currency(debt_currency)
        debt_account_id = str(fields["debt_account_id"])
        return {
            "id": str(uuid4()),
            "version": 1,
            "name": fields["name"],
            "debt_account_id": debt_account_id,
            "currency": currency,
            "archived": False,
            "assumptions": fields.get("assumptions"),
            "segments": [
                {
                    "id": str(uuid4()),
                    "source_account_id": str(fields["source_account_id"]),
                    "amount_minor": parse_minor_units(fields["amount"], currency),
                    "schedule": _frozen_schedule(fields["schedule"]),
                    "until": None,
                }
            ],
        }
    raise ValueError(kind)


def seed_plan(
    db, records, group, owner, member, kind, fields, participants=(), responsibilities=()
):
    from uuid import uuid4

    from argus.domain.owner_scope import PERSONAL
    from argus.domain.recording.money_postgres import load_owner
    from psycopg import sql
    from psycopg.types.json import Jsonb

    debt_currency = None
    if kind == "debt":
        accounts = load_owner(records, db, owner, scope=PERSONAL)
        debt = next(
            s.account for s in accounts if s.account.id == str(fields["debt_account_id"])
        )
        debt_currency = debt.currency
    body = _frozen_plan_body(kind, fields, debt_currency=debt_currency)
    table_name, ref = {
        "budget": ("financial_budgets", "budget_id"),
        "bill": ("financial_expectations", "expectation_id"),
        "goal": ("financial_goals", "goal_id"),
        "debt": ("financial_debt_plans", "debt_plan_id"),
    }[kind]
    db.execute("select set_config('argus.plan_actor',%s,true)", (owner,))
    if kind == "debt":
        db.execute(
            "insert into public.financial_debt_plans (id,user_id,debt_account_id,body) values (%s,%s,%s,%s)",
            (body["id"], owner, body["debt_account_id"], Jsonb(body)),
        )
    else:
        db.execute(
            sql.SQL("insert into public.{} (id,user_id,body) values (%s,%s,%s)").format(
                sql.Identifier(table_name)
            ),
            (body["id"], owner, Jsonb(body)),
        )
    binding = str(
        db.execute(
            sql.SQL(
                "insert into public.household_plan_bindings (household_id,owner_membership_id,owner_user_id,kind,{},first_shared_revision) "
                "values (%s,%s,%s,%s,%s,1) returning id"
            ).format(sql.Identifier(ref)),
            (group, member, owner, kind, body["id"]),
        ).fetchone()[0]
    )
    db.execute(
        "insert into public.household_plan_receipts"
        " (actor_id,membership_id,operation,idempotency_key,identity_hash,binding_id)"
        " values (%s,%s,'create',%s,'retained-fixture',%s)",
        (owner, member, str(uuid4()), binding),
    )
    for participant in participants:
        db.execute(
            "insert into public.household_plan_participants (binding_id,household_id,membership_id,permission,granted_revision) "
            "values (%s,%s,%s,'edit',1)",
            (binding, group, participant),
        )
    if responsibilities:
        from tests.account_deletion_fixtures import NOW

        for responsible, amount_minor in responsibilities:
            db.execute(
                "insert into public.financial_plan_responsibilities"
                " (kind,definition_id,owner_id,revision,membership_id,amount_minor,agreed_date)"
                " values (%s,%s,%s,1,%s,%s,%s)",
                (kind, body["id"], owner, responsible, amount_minor, NOW.date()),
            )
    return {
        "id": body["id"],
        "body": body,
        "binding": binding,
        "owner": owner,
        "ref": ref,
        "kind": kind,
    }


def seed_contribution(
    db, repository, plan_row, actor, member, account_id, amount, *, target=None, note=None
):
    from uuid import uuid4

    from argus.domain.owner_scope import PERSONAL
    from argus.domain.recording import canonical_groups
    from argus.domain.recording.loop_reads import personal_share
    from argus.domain.recording.money_plan import plan
    from argus.domain.recording.money_postgres import persist
    from argus.domain.recording.money_reads import render_activity
    from argus.domain.recording.money_schemas import MoneyRequest
    from psycopg import sql
    from psycopg.types.json import Jsonb

    from tests.account_deletion_fixtures import NOW

    owners = {actor, plan_row["owner"]}
    canonical = canonical_groups.load(repository, db, owners, scope=PERSONAL)
    req = MoneyRequest(
        kind="transfer" if target else "expense",
        amount=amount,
        occurred_at=NOW,
        time_zone="UTC",
        note=note,
        **(
            {"source_account_id": account_id, "destination_account_id": target}
            if target
            else {"account_id": account_id}
        ),
    )
    result = plan(canonical.records, req, None, NOW, actor_id=actor)
    account_owners = {r.account.id: r.account.user_id for r in canonical.records}
    persist(db, actor, result, account_owners)
    canonical = canonical_groups.load(repository, db, owners, scope=PERSONAL)
    activity = render_activity(
        result.activity_id, canonical.history[result.activity_id], result.revision
    )
    accepted = dict(
        kind=activity["kind"],
        currency=activity["currency"],
        legs=[(leg["role"], leg["account_id"]) for leg in activity["legs"]],
        date=NOW.date().isoformat(),
        counting=True,
        treatment="add",
    )
    if target:
        destination = next(
            stored.account for stored in canonical.records if stored.account.id == target
        )
        accepted.update(
            source_account_id=account_id,
            destination_account_id=target,
            destination_owner_id=account_owners[target],
            # Frozen from goal_projection.contribution_minor for full-share cash transfers.
            reviewed_personal_minor=personal_share(
                activity["amount_minor"], destination.ownership_share_bps
            ),
        )
    claim = str(uuid4())
    purpose = {"budget": "spending", "bill": "bill_payment", "goal": "goal_saving"}[
        plan_row["kind"]
    ]
    db.execute(
        sql.SQL(
            "insert into public.financial_plan_links"
            " (claim_id,user_id,binding_id,contributor_membership_id,purpose,{},snapshot,attribution,activity_owner_id,activity_id,activity_revision)"
            " values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"
        ).format(sql.Identifier(plan_row["ref"])),
        (
            claim,
            plan_row["owner"],
            plan_row["binding"],
            member,
            purpose,
            plan_row["id"],
            Jsonb({}),
            Jsonb(accepted),
            actor,
            result.activity_id,
            result.revision,
        ),
    )
    return claim


def seed_allocation(db, plan_row, actor, member, account_id):
    db.execute(
        "insert into public.financial_goal_allocations"
        " (goal_id,goal_owner_id,account_id,account_owner_id,unlinked_minor,ordinal,binding_id,contributor_membership_id)"
        " values (%s,%s,%s,%s,1500,0,%s,%s)",
        (
            plan_row["id"],
            plan_row["owner"],
            account_id,
            actor,
            plan_row["binding"],
            member,
        ),
    )


def seed_invitation_history(db, group, sender, member, accepted_by, now):
    invite = seed_retired_invite(
        db,
        group,
        sender,
        now,
        token_hash=uuid.uuid4().hex,
        digest=f"v2.{uuid.uuid4().hex[:8]}.{uuid.uuid4().hex}{uuid.uuid4().hex}",
    )
    db.execute(
        "insert into public.invite_sender_refs(user_id) values(%s)"
        " on conflict (user_id) do nothing",
        (sender,),
    )
    sender_ref = db.execute(
        "select ref from public.invite_sender_refs where user_id=%s", (sender,)
    ).fetchone()[0]
    db.execute(
        "update public.household_invitations set accepted_by=%s,accepted_at=%s,accepted_membership_id=%s where id=%s",
        (accepted_by, now, member, invite),
    )
    db.execute(
        "insert into public.invite_referrals (kind,household_invitation_id,sender_ref,sender_user_id,sent_at,accepted_at,acceptor_user_id)"
        " values ('household',%s,%s,%s,%s,%s,%s)",
        (invite, sender_ref, sender, now, now, accepted_by),
    )


def seed_departure(db, group, member, now, *, binding=None):
    db.execute(
        "update public.household_members set left_at=%s where id=%s", (now, member)
    )
    if binding:
        db.execute(
            "update public.household_plan_bindings set departed_at=%s,retained_revision=1 where id=%s",
            (now, binding),
        )
    db.execute(
        "insert into public.household_plan_archived_activities"
        " select binding_id,activity_id,activity_owner_id,activity_revision from public.financial_plan_links"
        " where contributor_membership_id=%s on conflict do nothing",
        (member,),
    )
    db.execute(
        "insert into public.household_plan_archived_claims "
        " (binding_id,claim_id,activity_id,activity_owner_id,activity_revision,released,membership_ended_at,last_applied_minor)"
        " select binding_id,claim_id,activity_id,activity_owner_id,activity_revision,released_at is not null,%s,null"
        " from public.financial_plan_links where contributor_membership_id=%s on conflict do nothing",
        (now, member),
    )
    db.execute(
        "insert into public.household_plan_archived_allocations "
        " (binding_id,allocation_id,revision,membership_ended_at,last_supported_minor,owner_archived)"
        " select binding_id,id,revision,%s,unlinked_minor,false"
        " from public.financial_goal_allocations where contributor_membership_id=%s on conflict do nothing",
        (now, member),
    )
    db.execute(
        "update public.household_account_grants set revoked_at=%s where household_id=%s"
        " and (owner_membership_id=%s or recipient_membership_id=%s)",
        (now, group, member, member),
    )
