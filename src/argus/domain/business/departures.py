"""Remove a departing member without attributing their history to another person."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from psycopg import sql

from argus.domain.business.custody_graph import (
    READ_STATES,
    Heir,
    PostgresBusinessCustodyGraph,
    businesses_naming,
    rewritten,
    rows_holding,
)


class PostgresBusinessDepartures:
    def __init__(self, connections: Any):
        self.connections = connections

    def detach(self, *, user_id: str, run_id: str, claim_id: str) -> None:
        with self.connections.connection() as db, db.transaction():
            db.execute("set local lock_timeout='5s'; set local statement_timeout='60s'")
            PostgresBusinessCustodyGraph._claim(db, user_id, run_id, claim_id)
            _, named = businesses_naming(db, user_id)
            spaces = db.execute(
                "select id::text,created_by::text,current_owner_id::text from public.spaces where id=any(%s::uuid[]) and created_by<>%s order by id for update",
                (named, user_id),
            ).fetchall()
            # Seen writes and notices take the Business first, then these rows.
            db.execute(
                "delete from public.business_transfer_mail_outbox where recipient_id=%s or owner_id=%s or target_id=%s",
                (user_id, user_id, user_id),
            )
            db.execute(
                "delete from public.business_close_mail_outbox where recipient_id=%s or owner_id=%s",
                (user_id, user_id),
            )
            for table in READ_STATES:
                db.execute(
                    sql.SQL(
                        "delete from public.{} t using public.spaces s where t.person_id=%s"
                        " and s.id=t.space_id and s.created_by<>%s"
                    ).format(sql.Identifier(table)),
                    (user_id, user_id),
                )
            for space, custodian, owner in spaces:
                if owner == user_id:
                    db.execute(
                        "update public.spaces set current_owner_id=null where id=%s and closed_at is not null",
                        (space,),
                    )
                    owner = None
                db.execute(
                    "update public.business_access_invites set revoked_at=clock_timestamp() where space_id=%s and (recipient_id=%s or issuer_id=%s) and accepted_at is null and revoked_at is null",
                    (space, user_id, user_id),
                )
                access = db.execute(
                    "delete from public.business_client_grants where space_id=%s and grantee_id=%s",
                    (space, user_id),
                ).rowcount
                db.execute(
                    "update public.business_ownership_transfers set status='cancelled',resolved_at=clock_timestamp() where space_id=%s and status='pending' and (owner_id=%s or target_id=%s)",
                    (space, user_id, user_id),
                )
                # The rows of an attempt that stopped half way already hold its alias.
                saved = db.execute(
                    "select actor_id::text from argus_private.business_departure_aliases where space_id=%s and deletion_run_id=%s order by started_at limit 1",
                    (space, run_id),
                ).fetchone()
                alias = saved[0] if saved else str(uuid4())
                heirs = {
                    Heir.ALIAS: alias,
                    Heir.ISSUER: owner or custodian,
                    Heir.NOBODY: None,
                }
                changes: dict[str, list[tuple[str, dict, dict]]] = {}
                for table, tid, old in rows_holding(db, space, user_id, lock=True):
                    new = rewritten(table, old, user_id, heirs)
                    if new != old:
                        changes.setdefault(table, []).append((tid, old, new))
                # The alias keeps the Business in the final check once their grant is gone.
                if not changes and not access:
                    continue
                db.execute(
                    "insert into argus_private.business_departure_aliases(space_id,actor_id,departing_user_id,deletion_run_id,claim_id) values(%s,%s,%s,%s,%s) on conflict(actor_id) do update set claim_id=excluded.claim_id",
                    (space, alias, user_id, run_id, claim_id),
                )
                db.execute(
                    "select set_config('argus.business_departure_actor',%s,true)",
                    (alias,),
                )
                db.execute(
                    "set constraints business_action_receipts_turn_key_space_id_actor_id_fkey deferred"
                )
                for table, rows in changes.items():
                    PostgresBusinessCustodyGraph._write(
                        db,
                        space,
                        table,
                        rows,
                        # No guard asks for a proof of a departure's financial rows.
                        proven=not table.startswith("financial_"),
                    )
                db.execute("set constraints all immediate")
                db.execute(
                    "delete from argus_private.business_custody_changes where space_id=%s",
                    (space,),
                )

    def complete(self, *, user_id: str, run_id: str, claim_id: str) -> None:
        with self.connections.connection() as db, db.transaction():
            PostgresBusinessCustodyGraph._claim(db, user_id, run_id, claim_id)
            if db.execute("select 1 from auth.users where id=%s", (user_id,)).fetchone():
                raise RuntimeError("business_custody_auth_not_deleted")
            db.execute(
                "update argus_private.business_departure_aliases set departing_user_id=null,claim_id=null,identity_cleaned_at=coalesce(identity_cleaned_at,clock_timestamp()) where deletion_run_id=%s",
                (run_id,),
            )
