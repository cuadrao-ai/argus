"""Consent references canonical definitions and immutable original revisions."""

from typing import Any

from argus.domain.household import planning_store
from argus.domain.household.errors import HouseholdNotFound
from argus.domain.household.planning_store import binding as binding
from argus.domain.household.planning_store import definition as definition
from argus.domain.household.planning_store import members as members
from argus.domain.household.planning_store import participants as participants
from argus.domain.household.planning_store import table as table
from argus.domain.planning import model
from argus.domain.recording.errors import StaleVersion
from psycopg.types.json import Jsonb


def save(c: Any, kind: str, owner: str, body: dict, actor: str) -> None:
    name, _, __ = table(kind)
    c.execute("select set_config('argus.plan_actor',%s,true)", (actor,))
    stored = {k: v for k, v in body.items() if k != "allocations"}
    if kind == "debt":
        c.execute(
            f"insert into public.{name}(id,user_id,debt_account_id,body) values(%s,%s,%s,%s) on conflict(id,user_id) do update set body=excluded.body",
            (body["id"], owner, body["debt_account_id"], Jsonb(stored)),
        )
    else:
        c.execute(
            f"insert into public.{name}(id,user_id,body) values(%s,%s,%s) on conflict(id,user_id) do update set body=excluded.body",
            (body["id"], owner, Jsonb(stored)),
        )


def replace_participants(
    c: Any, b: dict, proposed: list, people: dict, now: Any, revision: int
) -> None:
    seen = set()
    for entry in proposed:
        mid = str(entry.membership_id)
        if (
            mid in seen
            or mid == b["owner_mid"]
            or mid not in people
            or not people[mid]["active"]
        ):
            model.fail("plan_participant_invalid", "Choose each current person once.")
        seen.add(mid)
    previous = {
        str(mid): version
        for mid, version in c.execute(
            "select membership_id,granted_revision from public.household_plan_participants where binding_id=%s and revoked_at is null",
            (b["id"],),
        ).fetchall()
    }
    c.execute(
        "update public.household_plan_participants set revoked_at=%s where binding_id=%s and revoked_at is null",
        (now, b["id"]),
    )
    for entry in proposed:
        c.execute(
            "insert into public.household_plan_participants(binding_id,household_id,membership_id,permission,granted_revision) values(%s,%s,%s,%s,%s) on conflict(binding_id,membership_id) do update set permission=excluded.permission,revoked_at=null,granted_revision=excluded.granted_revision",
            (
                b["id"],
                b["household_id"],
                str(entry.membership_id),
                entry.permission,
                previous.get(str(entry.membership_id), revision),
            ),
        )


def require_write(b: dict, body: dict, expected: int, *, owner=False, own=False) -> None:
    if b["departed_at"] or body["archived"]:
        model.fail("plan_read_only", "This shared plan is archived and read-only.")
    if owner and not b["is_owner"] or not own and not owner and b["permission"] != "edit":
        raise HouseholdNotFound()
    if body["version"] != expected:
        raise StaleVersion()


def responsibilities(c: Any, b: dict, revision: int, rows=None) -> list:
    identity = (b["kind"], b["definition_id"], b["owner_id"])
    if rows is not None:
        c.execute(
            "delete from public.financial_plan_responsibilities where kind=%s and definition_id=%s and owner_id=%s and revision=%s",
            (*identity, revision),
        )
        for row in rows:
            c.execute(
                "insert into public.financial_plan_responsibilities(kind,definition_id,owner_id,revision,membership_id,amount_minor,period,occurrence_id,schedule_id,agreed_date) values(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (*identity, revision, *row),
            )
    return planning_store.responsibilities(c, b, revision)
