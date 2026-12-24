"""Deletion-only Business custody movement, after verified object preparation."""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from enum import Enum
from itertools import batched
from typing import Any

from psycopg import sql
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool
from pydantic import TypeAdapter

from argus.domain.business.contracts.actions import Command, canonical_input_hash
from argus.domain.business.custody_objects import CustodyReservation

#: The name every departure rewrite writes over an erased member's rows; the
#: activity feed names a departure alias the same way.
ERASED_NAME = "Exmiembro"


class CustodyGraphError(RuntimeError):
    pass


@dataclass(frozen=True)
class CustodyMoveResult:
    space_id: str
    custodian_id: str
    moved: bool


# Each selector derives from the locked roots, never from all rows owned by U.
# UUID arrays need explicit casts even when the scoped set is empty.
FAMILIES = {
    "financial_accounts": "owner_space_id=%(s)s",
    "financial_source_connections": "owner_space_id=%(s)s",
    "financial_import_events": "owner_space_id=%(s)s",
    "financial_records": "id=any(%(records)s::uuid[])",
    "financial_record_revisions": "record_id=any(%(records)s::uuid[])",
    "financial_activity_groups": "id=any(%(activities)s::uuid[])",
    "financial_activity_revisions": "activity_id=any(%(activities)s::uuid[])",
    "financial_activity_memberships": "activity_id=any(%(activities)s::uuid[])",
    "financial_activity_receipts": "activity_id=any(%(activities)s::uuid[])",
    "financial_operation_receipts": "record_id=any(%(records)s::uuid[])",
    "financial_observation_coverage": "account_id=any(%(accounts)s::uuid[])",
    "financial_asset_details": "account_id=any(%(accounts)s::uuid[])",
    "financial_asset_changes": "account_id=any(%(accounts)s::uuid[])",
    "financial_account_idempotency": "account_id=any(%(accounts)s::uuid[])",
    "financial_import_account_links": "connection_id=any(%(connections)s::uuid[]) or account_id=any(%(accounts)s::uuid[])",
    "financial_document_extractions": "connection_id=any(%(connections)s::uuid[])",
    "financial_import_observations": "event_id=any(%(events)s::uuid[]) or connection_id=any(%(connections)s::uuid[])",
    "conversations": "owner_space_id=%(s)s",
    "messages": "conversation_id=any(%(conversations)s::uuid[])",
    "chat_turn_lifecycles": "conversation_id=any(%(conversations)s::uuid[])",
    "conversation_read_states": "conversation_id=any(%(conversations)s::uuid[])",
    "business_fiscal_operations": "space_id=%(s)s",
    "business_fiscal_observations": "space_id=%(s)s",
    "business_invoice_issues": "space_id=%(s)s",
    "business_sources": "space_id=%(s)s",
    "business_draft_revisions": "space_id=%(s)s",
    "business_draft_sources": "space_id=%(s)s",
    "business_questions": "space_id=%(s)s",
    "business_turns": "space_id=%(s)s",
    "business_action_receipts": "space_id=%(s)s",
    "business_client_grants": "space_id=%(s)s",
    "business_access_invites": "space_id=%(s)s",
    "business_receipt_reading_consents": "space_id=%(s)s",
    "business_receipt_consent_commands": "space_id=%(s)s",
    "business_ai_consents": "space_id=%(s)s",
    "business_lifecycle_commands": "space_id=%(s)s",
    "business_ownership_transfers": "space_id=%(s)s",
    "business_document_settlements": "space_id=%(s)s",
}


class Heir(Enum):
    """What takes a person's place where a row names them."""

    #: The name that history keeps for them in one Business.
    ALIAS = "alias"
    #: The account that holds a Business after its creator.
    CUSTODIAN = "custodian"
    #: Whoever answers now for the access they gave.
    ISSUER = "issuer"
    NOBODY = "nobody"
    #: The row leaves with them.
    ROW_REMOVED = "row_removed"


#: The fields that name a person, in a column or at any depth of a document.
#: ``argus_private.business_custody_identity_json`` holds the same two groups.
PERSON_KEYS = {
    "recipient_id": Heir.ALIAS,
    "actor_id": Heir.ALIAS,
    "issuer_id": Heir.ALIAS,
    "consenting_actor_id": Heir.ALIAS,
    "revoked_by": Heir.ALIAS,
    "user_id": Heir.CUSTODIAN,
    "owner_id": Heir.CUSTODIAN,
    "record_owner_id": Heir.CUSTODIAN,
    "reversal_of_owner_id": Heir.CUSTODIAN,
    "activity_owner_id": Heir.CUSTODIAN,
    "account_owner_id": Heir.CUSTODIAN,
    "goal_owner_id": Heir.CUSTODIAN,
    "destination_owner_id": Heir.CUSTODIAN,
}

#: A move has a time limit per statement, so none grows with the Business.
ROWS_PER_STATEMENT = 500

#: Rows that a foreign key rewrites together with the row they belong to.
CASCADED = frozenset({"conversation_read_states"})

#: The kinds of source whose key names its author, as ``<kind>:<person>:<key>``.
AUTHORED_SOURCES = ("web", "capture")


@dataclass(frozen=True)
class PersonColumns:
    """The columns of a table that name a person, what each one holds after them,
    and the row's way to a Business."""

    columns: Mapping[str, Heir]
    business: str = "t.space_id"
    parent: str = ""
    #: Conditions for an id held in text or inside a document.
    texts: tuple[str, ...] = ()

    def names_person(self) -> str:
        columns = (f"t.{column}=%(person)s::uuid" for column in self.columns)
        return " or ".join((*columns, *self.texts))


_PERSON_TEXT = "%(person)s::uuid::text"
_ACCOUNT = "join public.financial_accounts p on p.id=t.account_id"
_CONVERSATION = "join public.conversations p on p.id=t.conversation_id"
_RECORD = (
    "join public.financial_records r on r.id=t.record_id"
    " left join public.financial_accounts p on p.id=r.account_id"
)
_RECORD_BUSINESS = "coalesce(r.owner_space_id,p.owner_space_id)"

#: How a person's id leads to every Business that names them. A column that a
#: foreign key ties to one of these needs no entry of its own.
PERSON_COLUMNS = {
    "spaces": PersonColumns(
        {"created_by": Heir.CUSTODIAN, "current_owner_id": Heir.NOBODY}, "t.id"
    ),
    "business_client_grants": PersonColumns(
        {
            "grantee_id": Heir.ROW_REMOVED,
            "issuer_id": Heir.ISSUER,
            "historical_issuer_id": Heir.ALIAS,
        }
    ),
    "business_access_invites": PersonColumns(
        {
            "recipient_id": Heir.ALIAS,
            "issuer_id": Heir.ISSUER,
            "historical_issuer_id": Heir.ALIAS,
        }
    ),
    "business_turns": PersonColumns({"actor_id": Heir.ALIAS}),
    "business_action_receipts": PersonColumns({"actor_id": Heir.ALIAS}),
    "business_sources": PersonColumns(
        {},
        texts=tuple(
            f"starts_with(t.source_key,'{kind}:'||{_PERSON_TEXT}||':')"
            for kind in AUTHORED_SOURCES
        ),
    ),
    "business_receipt_reading_consents": PersonColumns({"owner_id": Heir.ALIAS}),
    "business_receipt_consent_commands": PersonColumns({"owner_id": Heir.ALIAS}),
    "business_ai_consents": PersonColumns(
        {
            "owner_id": Heir.ALIAS,
            "consenting_actor_id": Heir.ALIAS,
            "issuer_id": Heir.ALIAS,
            "revoked_by": Heir.ALIAS,
        }
    ),
    "business_invoice_issues": PersonColumns(
        {},
        texts=(
            f"t.actor->>'actor_id'={_PERSON_TEXT}",
            f"t.actor->>'issuer_id'={_PERSON_TEXT}",
        ),
    ),
    "business_close_mail_outbox": PersonColumns(
        {"owner_id": Heir.ROW_REMOVED, "recipient_id": Heir.ROW_REMOVED}
    ),
    "business_lifecycle_commands": PersonColumns({"owner_id": Heir.ALIAS}),
    "business_ownership_transfers": PersonColumns(
        {"owner_id": Heir.ALIAS, "target_id": Heir.ALIAS}
    ),
    "business_transfer_mail_outbox": PersonColumns(
        {
            "owner_id": Heir.ROW_REMOVED,
            "target_id": Heir.ROW_REMOVED,
            "recipient_id": Heir.ROW_REMOVED,
        },
        "p.space_id",
        "join public.business_ownership_transfers p on p.id=t.transfer_id",
    ),
    "financial_document_extractions": PersonColumns(
        {"user_id": Heir.CUSTODIAN},
        "p.owner_space_id",
        "join public.financial_source_connections p on p.id=t.connection_id",
        # An upload nobody read yet has no receipt, so only its binding names them.
        (
            f"t.preparation_binding->'actor'->>'actor_id'={_PERSON_TEXT}",
            f"t.preparation_binding->'actor'->>'issuer_id'={_PERSON_TEXT}",
        ),
    ),
    "financial_account_idempotency": PersonColumns(
        {"user_id": Heir.CUSTODIAN}, "p.owner_space_id", _ACCOUNT
    ),
    "financial_asset_changes": PersonColumns(
        {"recorded_by": Heir.ALIAS}, "p.owner_space_id", _ACCOUNT
    ),
    "financial_record_revisions": PersonColumns(
        {"recorded_by": Heir.NOBODY, "reversal_of_owner_id": Heir.CUSTODIAN},
        _RECORD_BUSINESS,
        _RECORD,
    ),
    "financial_activity_memberships": PersonColumns(
        {"user_id": Heir.CUSTODIAN}, _RECORD_BUSINESS, _RECORD
    ),
    "financial_activity_groups": PersonColumns(
        {"user_id": Heir.CUSTODIAN},
        "p.owner_space_id",
        "join public.financial_import_events p on p.activity_id=t.id",
    ),
    "messages": PersonColumns(
        {"user_id": Heir.CUSTODIAN}, "p.owner_space_id", _CONVERSATION
    ),
    "chat_turn_lifecycles": PersonColumns(
        {"user_id": Heir.CUSTODIAN}, "p.owner_space_id", _CONVERSATION
    ),
}

_NAMING_ROWS = " union ".join(
    f"select '{table}',({named.business})::text from public.{table} t {named.parent}"
    f" where ({named.names_person()}) and {named.business} is not null"
    for table, named in PERSON_COLUMNS.items()
)

#: The Businesses the person's own deletion run already took them out of.
_DEPARTED = (
    "select null,b.space_id::text from argus_private.account_deletion_runs d join ("
    "select space_id,deletion_run_id from argus_private.business_departure_aliases"
    " union all select space_id,deletion_run_id from argus_private.business_custody_moves"
    ") b on b.deletion_run_id=d.id where d.user_id=%(person)s::uuid"
)

#: What is read of a stored original: all that can name a person, never its bytes.
_READ_COLUMNS = {
    "financial_document_extractions": (
        "connection_id",
        "user_id",
        "draft",
        "batch",
        "pair_read",
        "preparation_job",
        "preparation_binding",
        "source_path",
        "rebuilt_path",
    )
}


#: What each heir is worth to one person's departure. A place whose heir is left
#: out keeps naming them.
Heirs = Mapping[Heir, str | None]


def _identity(value: Any, person: str, heirs: Heirs) -> Any:
    """Rewrite typed identity fields; source text and durable IDs are untouched."""
    if isinstance(value, list):
        return [_identity(v, person, heirs) for v in value]
    if not isinstance(value, dict):
        return value
    result = {
        k: heirs.get(PERSON_KEYS[k], person)
        if v == person and k in PERSON_KEYS
        else _identity(v, person, heirs)
        for k, v in value.items()
    }
    if value.get("actor_id") == person and "display_name" in value:
        result["display_name"] = ERASED_NAME
    if value.get("issuer_id") == person and "issuer_display_name" in value:
        result["issuer_display_name"] = ERASED_NAME
    return result


def _without_person(table: str, row: dict[str, Any], person: str, heirs: Heirs) -> dict:
    """The row with each declared place that names the person given to its heir."""
    new = _identity(row, person, heirs)
    if table in PERSON_COLUMNS:
        for column, heir in PERSON_COLUMNS[table].columns.items():
            if row.get(column) == person:
                new[column] = heirs.get(heir, person)
    if table == "business_sources":
        kind, _, rest = row["source_key"].partition(":")
        if kind in AUTHORED_SOURCES and rest.startswith(f"{person}:"):
            new["source_key"] = f"{kind}:{heirs[Heir.ALIAS]}{rest[len(person) :]}"
    return new


def rewritten(table: str, row: dict[str, Any], person: str, heirs: Heirs) -> dict:
    """The row once the person is gone, with what the app derives from their name."""
    new = _without_person(table, row, person, heirs)
    alias = heirs[Heir.ALIAS]
    if row.get("issuer_id") == person and "historical_issuer_id" in row:
        new["historical_issuer_id"] = alias
    if table == "business_turns" and row["actor_id"] == person:
        new["sender_hash"] = hashlib.sha256(alias.encode()).hexdigest()
    if table == "business_action_receipts" and new["command"] != row["command"]:
        new["input_hash"] = _hash(new["command"])
    return new


def _hash(command: dict[str, Any]) -> str:
    return canonical_input_hash(TypeAdapter(Command).validate_python(command))


#: What a person has seen in a Business. It leaves with them.
READ_STATES = (
    "business_receipt_read_states",
    "business_receipt_document_read_states",
)


def clear_receipt_read_states(db: Any, space_id: str, person_id: str) -> None:
    for table in READ_STATES:
        db.execute(
            sql.SQL("delete from public.{} where space_id=%s and person_id=%s").format(
                sql.Identifier(table)
            ),
            (space_id, person_id),
        )


def businesses_naming(connection: Any, person_id: str) -> tuple[set[str], list[str]]:
    """The tables whose columns name the person, and every Business to read for them.

    A Business this run already took them out of stays in, for a name left inside a
    document.
    """
    rows = connection.execute(
        f"{_NAMING_ROWS} union {_DEPARTED}", {"person": person_id}
    ).fetchall()
    return {table for table, _ in rows if table}, sorted({space for _, space in rows})


def _names(table: str, row: dict[str, Any], person: str) -> bool:
    return _without_person(table, row, person, dict.fromkeys(Heir)) != row or any(
        f"/{person}/" in (row.get(k) or "") or (row.get(k) or "").startswith(f"{person}/")
        for k in ("source_path", "rebuilt_path")
    )


def rows_holding(
    db: Any, space: str, person: str, *, lock: bool = False
) -> Iterator[tuple[str, str, dict[str, Any]]]:
    """Each row of a Business that holds the person's id: its table, place and value."""
    scope = PostgresBusinessCustodyGraph._scope(db, space, person, lock=False)
    for table, predicate in FAMILIES.items():
        columns = _READ_COLUMNS.get(table)
        rows = db.execute(
            sql.SQL(
                "select to_jsonb(t)-'tid',tid::text from (select ctid tid,{} from public.{}) t where ("
            ).format(
                sql.SQL(",").join(map(sql.Identifier, columns))
                if columns
                else sql.SQL("*"),
                sql.Identifier(table),
            )
            + sql.SQL(predicate)
            + sql.SQL(") and strpos(to_jsonb(t)::text,%(person)s)>0 order by tid")
            + sql.SQL(" for update" if lock else ""),
            {**scope, "person": person},
        )
        for row, tid in rows:
            yield table, tid, row


def retained_dependencies(connection: Any, departing_user_id: str) -> tuple[str, ...]:
    """Deletion must stop before Storage/Auth erase while any Business depends on U."""
    dependencies, spaces = businesses_naming(connection, departing_user_id)
    for space in spaces:
        for table, _, row in rows_holding(connection, space, departing_user_id):
            if _names(table, row, departing_user_id):
                dependencies.add(table)
    return tuple(sorted(dependencies))


class PostgresBusinessCustodyGraph:
    def __init__(self, pool: ConnectionPool) -> None:
        self.pool = pool

    def detach(
        self,
        *,
        space_id: str,
        departing_user_id: str,
        reservation: CustodyReservation,
        deletion_run_id: str,
        claim_id: str,
    ) -> CustodyMoveResult:
        with self.pool.connection() as db, db.transaction():
            db.execute("set local lock_timeout='5s'; set local statement_timeout='60s'")
            self._claim(db, departing_user_id, deletion_run_id, claim_id)
            space = db.execute(
                "select created_by::text,current_owner_id::text,closed_at from public.spaces where id=%s and kind='business' for update",
                (space_id,),
            ).fetchone()
            saved = db.execute(
                "select custodian_id::text,deleted_actor_id::text,moved_at from argus_private.business_custody_reservations where space_id=%s for update",
                (space_id,),
            ).fetchone()
            if (
                reservation.space_id != space_id
                or not saved
                or saved[:2] != (reservation.custodian_id, reservation.deleted_actor_id)
            ):
                raise CustodyGraphError("business_custody_reservation_mismatch")
            if not space or space[0] not in (departing_user_id, reservation.custodian_id):
                raise CustodyGraphError("business_custody_scope_mismatch")
            if space[0] == reservation.custodian_id:
                if saved[2] is None:
                    raise CustodyGraphError("business_custody_incomplete")
                return CustodyMoveResult(space_id, reservation.custodian_id, False)
            if space[1] == departing_user_id and space[2] is None:
                raise CustodyGraphError("business_owner_must_exit")
            if not db.execute(
                "select u.id from auth.users u join argus_private.account_placeholders p on p.id=u.id where u.id=%s and not coalesce(u.is_anonymous,false) and u.email_confirmed_at is not null and u.banned_until>clock_timestamp() and u.raw_app_meta_data->>'placeholder'='true' and u.email like 'exmiembro+%%@cuadrao.invalid' and u.phone is null for share of u,p",
                (reservation.custodian_id,),
            ).fetchone():
                raise CustodyGraphError("business_custody_placeholder_invalid")
            db.execute(
                "update public.business_access_invites set revoked_at=clock_timestamp() where space_id=%s and (recipient_id=%s or issuer_id=%s) and accepted_at is null and revoked_at is null",
                (space_id, departing_user_id, departing_user_id),
            )
            db.execute(
                "delete from public.business_client_grants where space_id=%s and grantee_id=%s",
                (space_id, departing_user_id),
            )
            scope = self._scope(db, space_id, departing_user_id)
            graph = self._lock_graph(db, scope, departing_user_id)
            copies = self._copies(db, space_id, graph)
            db.execute(
                "insert into argus_private.business_custody_moves(space_id,departing_user_id,deletion_run_id,claim_id) values(%s,%s,%s,%s) on conflict(space_id) do update set claim_id=excluded.claim_id where business_custody_moves.departing_user_id=excluded.departing_user_id and business_custody_moves.deletion_run_id=excluded.deletion_run_id",
                (space_id, departing_user_id, deletion_run_id, claim_id),
            )
            deletion_at = db.execute(
                "select to_jsonb(started_at)#>>'{}' from argus_private.business_custody_moves where space_id=%s",
                (space_id,),
            ).fetchone()[0]
            db.execute(
                "select set_config('argus.business_custody_space',%s,true)", (space_id,)
            )
            db.execute("select set_config('argus.locked_history_writer','deletion',true)")
            keys = db.execute(
                "select constraint_name from argus_private.business_custody_deferred_keys"
            ).fetchall()
            db.execute(
                sql.SQL("set constraints {} deferred").format(
                    sql.SQL(",").join(sql.Identifier(k[0]) for k in keys)
                )
            )
            # A minimal nameless profile is required by existing Business chat keys.
            db.execute(
                "insert into public.profiles(id,email,username) select id,email,%s from auth.users where id=%s on conflict(id) do nothing",
                ("exmiembro-" + reservation.custodian_id[:8], reservation.custodian_id),
            )
            self._remove_transport(db, scope, departing_user_id)
            owner = space[1] if space[1] != departing_user_id else None
            heirs = {
                Heir.ALIAS: reservation.deleted_actor_id,
                Heir.CUSTODIAN: reservation.custodian_id,
                Heir.ISSUER: owner or reservation.custodian_id,
                Heir.NOBODY: None,
            }
            for table, rows in graph.items():
                if table in CASCADED:
                    continue
                self._write(
                    db,
                    space_id,
                    table,
                    [
                        (
                            tid,
                            old,
                            self._rewrite(
                                table, old, departing_user_id, heirs, copies, deletion_at
                            ),
                        )
                        for tid, old in rows
                        if table != "business_client_grants"
                        or old["grantee_id"] != departing_user_id
                    ],
                )
            if db.execute(
                "select 1 from public.business_action_receipts r join public.business_turns t on t.turn_key=r.turn_key where r.space_id=%s and (r.actor_id<>t.actor_id or r.actor is distinct from t.plan_actor or r.command is distinct from t.plan->'actions'->r.action_index) limit 1",
                (space_id,),
            ).fetchone():
                raise CustodyGraphError("business_custody_plan_mismatch")
            old = db.execute(
                "select ctid::text,to_jsonb(s) from public.spaces s where id=%s",
                (space_id,),
            ).fetchone()
            new = rewritten("spaces", old[1], departing_user_id, heirs)
            self._write(db, space_id, "spaces", [(*old, new)])
            db.execute("set constraints all immediate")
            db.execute(
                "update argus_private.business_custody_reservations set moved_at=clock_timestamp() where space_id=%s",
                (space_id,),
            )
            db.execute(
                "delete from argus_private.business_custody_changes where space_id=%s",
                (space_id,),
            )
            return CustodyMoveResult(space_id, reservation.custodian_id, True)

    @staticmethod
    def _claim(db: Any, user: str, run: str, claim: str) -> None:
        if (
            db.execute(
                "select 1 from argus_private.account_deletion_runs where id=%s and user_id=%s and claim_id=%s and status<>'done' and claimed_until>clock_timestamp() for update",
                (run, user, claim),
            ).fetchone()
            is None
        ):
            raise CustodyGraphError("business_custody_claim_lost")

    @staticmethod
    def _scope(db: Any, space: str, user: str, *, lock: bool = True) -> dict[str, Any]:
        def ids(table: str, predicate: str, params: tuple[Any, ...]) -> list[str]:
            return [
                r[0]
                for r in db.execute(
                    sql.SQL("select id::text from public.{} where ").format(
                        sql.Identifier(table)
                    )
                    + sql.SQL(predicate)
                    + sql.SQL(" order by id for update" if lock else " order by id"),
                    params,
                )
            ]

        scope = {"s": space}
        for table, name in (
            ("financial_accounts", "accounts"),
            ("financial_source_connections", "connections"),
            ("financial_import_events", "events"),
            ("conversations", "conversations"),
        ):
            scope[name] = ids(table, "owner_space_id=%s", (space,))
        scope["records"] = ids(
            "financial_records",
            "account_id=any(%s::uuid[]) or owner_space_id=%s",
            (scope["accounts"], space),
        )
        scope["activities"] = [
            r[0]
            for r in db.execute(
                "select distinct activity_id::text from public.financial_activity_memberships where record_id=any(%s::uuid[]) union select activity_id::text from public.financial_import_events where id=any(%s::uuid[]) and activity_id is not null union select purchase_activity_id::text from public.financial_record_revisions where record_id=any(%s::uuid[]) and purchase_activity_id is not null union select reversal_of_activity_id::text from public.financial_record_revisions where record_id=any(%s::uuid[]) and reversal_of_activity_id is not null",
                (scope["records"], scope["events"], scope["records"], scope["records"]),
            )
        ]
        if not lock:
            return scope
        for table, column, values in (
            ("financial_goal_allocations", "account_id", scope["accounts"]),
            ("financial_goal_allocation_revisions", "account_id", scope["accounts"]),
            ("financial_plan_links", "activity_id", scope["activities"]),
        ):
            if db.execute(
                sql.SQL(
                    "select exists(select 1 from public.{} where {}=any(%s::uuid[]))"
                ).format(sql.Identifier(table), sql.Identifier(column)),
                (values,),
            ).fetchone()[0]:
                raise CustodyGraphError("business_custody_cross_scope_link")
        return scope

    @staticmethod
    def _lock_graph(db: Any, scope: dict[str, Any], user: str) -> dict[str, list[Any]]:
        graph = {}
        for table, predicate in FAMILIES.items():
            rows = db.execute(
                sql.SQL("select ctid::text,to_jsonb(t) from public.{} t where ").format(
                    sql.Identifier(table)
                )
                + sql.SQL(predicate)
                + sql.SQL(" order by ctid for update"),
                scope,
            ).fetchall()
            for _, row in rows:
                if "user_id" in row and row["user_id"] != user:
                    raise CustodyGraphError("business_custody_cross_scope_owner")
                for field, name in (
                    ("record_id", "records"),
                    ("record_owner_id", None),
                    ("related_debt_account_id", "accounts"),
                    ("previous_debt_account_id", "accounts"),
                    ("connection_id", "connections"),
                    ("event_id", "events"),
                    ("account_id", "accounts"),
                ):
                    value = row.get(field)
                    if value is not None and (
                        (name and value not in scope[name])
                        or (field == "record_owner_id" and value != user)
                    ):
                        raise CustodyGraphError("business_custody_cross_scope_link")
            graph[table] = rows
        return graph

    @staticmethod
    def _copies(db: Any, space: str, graph: dict[str, list[Any]]) -> dict[str, str]:
        copies = {}
        custodian = db.execute(
            "select custodian_id::text from argus_private.business_custody_reservations where space_id=%s",
            (space,),
        ).fetchone()[0]
        for _, row in graph["financial_document_extractions"]:
            if row["source_bytes"] is not None:
                if hashlib.sha256(
                    bytes.fromhex(row["source_bytes"][2:])
                ).hexdigest() != row["draft"].get("sha256"):
                    raise CustodyGraphError("business_source_integrity_failed")
            for prefix in ("source", "rebuilt"):
                path = row[f"{prefix}_path"]
                if path is None:
                    continue
                saved = db.execute(
                    "select destination_path from argus_private.business_custody_objects where space_id=%s and source_path=%s and sha256=%s and size_bytes=%s and media_type=%s and verified_at is not null for share",
                    (
                        space,
                        path,
                        row[f"{prefix}_sha256"],
                        row[f"{prefix}_size_bytes"],
                        row[f"{prefix}_media_type"],
                    ),
                ).fetchone()
                kind = "sealed" if prefix == "source" else "rebuilt"
                expected = f"{kind}/{custodian}/{row['draft']['sha256']}"
                if (
                    not saved
                    or saved[0] != expected
                    or row[f"{prefix}_bucket"] != "financial-document-sources"
                ):
                    raise CustodyGraphError("business_custody_copy_unverified")
                copies[path] = saved[0]
        return copies

    @staticmethod
    def _rewrite(
        table: str,
        old: dict[str, Any],
        user: str,
        heirs: Heirs,
        copies: dict[str, str],
        deletion_at: str,
    ) -> dict[str, Any]:
        """A row under its custodian: the person rewritten, no secret or pending job."""
        new = rewritten(table, old, user, heirs)
        if table == "financial_document_extractions":
            for key in ("source_path", "rebuilt_path"):
                if old[key] is not None:
                    new[key] = copies[old[key]]
            # A departed person's pending provider job has no surviving authority.
            new["preparation_job"] = None
        if table == "financial_source_connections":
            for key in (
                "secret_ciphertext",
                "secret_key_fingerprint",
                "sync_cursor",
                "lease_holder",
                "lease_until",
            ):
                new[key] = None
            new["external_ref"] = "retained:" + old["id"]
        if (
            table
            in (
                "business_receipt_reading_consents",
                "business_ai_consents",
            )
            and old.get("owner_id") == user
            and old.get("revoked_at") is None
        ):
            new["revoked_at"] = deletion_at
            if table == "business_ai_consents":
                new["revoked_by"] = heirs[Heir.ALIAS]
        return new

    @staticmethod
    def _write(
        db: Any,
        space: str,
        table: str,
        rows: Iterable[tuple[str, dict[str, Any], dict[str, Any]]],
        *,
        proven: bool = True,
    ) -> None:
        """Write a table's rewritten rows, each part after the proof its guard reads."""
        changes = [
            (tid, {key: new[key] for key in new if new[key] != old.get(key)})
            for tid, old, new in rows
        ]
        rewrites = sql.SQL("unnest(%(tids)s::tid[],%(changes)s::jsonb[]) n(tid,changes)")
        for part in batched([row for row in changes if row[1]], ROWS_PER_STATEMENT):
            params = {
                "space": space,
                "table": table,
                "tids": [tid for tid, _ in part],
                "changes": [Jsonb(change) for _, change in part],
            }
            if proven:
                db.execute(
                    sql.SQL(
                        "insert into argus_private.business_custody_changes(space_id,table_name,old_row,new_row)"
                        " select %(space)s,%(table)s,to_jsonb(t),to_jsonb(t)||n.changes from {} join public.{} t on t.ctid=n.tid"
                    ).format(rewrites, sql.Identifier(table)),
                    params,
                )
            # Generated financial owner references derive from the rewritten details.
            columns = {key for _, change in part for key in change} - {
                "reversal_of_owner_id"
            }
            written = db.execute(
                sql.SQL(
                    "update public.{table} t set ({columns})=(select {columns} from jsonb_populate_record(t,n.changes)) from {rewrites} where t.ctid=n.tid"
                ).format(
                    table=sql.Identifier(table),
                    columns=sql.SQL(",").join(map(sql.Identifier, sorted(columns))),
                    rewrites=rewrites,
                ),
                params,
            )
            # A row that something else moved since it was read would be passed over.
            if written.rowcount != len(part):
                raise CustodyGraphError("business_custody_row_moved")

    @staticmethod
    def _remove_transport(db: Any, scope: dict[str, Any], user: str) -> None:
        db.execute(
            "delete from public.business_close_mail_outbox where space_id=%s or owner_id=%s or recipient_id=%s",
            (scope["s"], user, user),
        )
        db.execute(
            "delete from public.business_transfer_mail_outbox where transfer_id in"
            " (select id from public.business_ownership_transfers where space_id=%s)",
            (scope["s"],),
        )
        for table in ("checkpoint_writes", "checkpoint_blobs", "checkpoints"):
            db.execute(
                sql.SQL("delete from public.{} where thread_id=any(%s)").format(
                    sql.Identifier(table)
                ),
                (scope["conversations"],),
            )
        # Canonical sources/documents were locked first. Transport is not retained authority.
        db.execute(
            "delete from public.business_email_deliveries where space_id=%s",
            (scope["s"],),
        )
        db.execute(
            "delete from public.business_email_routes where space_id=%s", (scope["s"],)
        )
        db.execute(
            "delete from public.whatsapp_inbound_messages where destination_space_id=%s"
            " and transport_envelope is not null",
            (scope["s"],),
        )
        for table in (
            "financial_source_gmail_senders",
            "financial_shortcut_device_tokens",
        ):
            db.execute(
                sql.SQL(
                    "delete from public.{} where connection_id=any(%s::uuid[])"
                ).format(sql.Identifier(table)),
                (scope["connections"],),
            )
        clear_receipt_read_states(db, scope["s"], user)
        db.execute(
            "delete from public.business_sender_leases where space_id=%s", (scope["s"],)
        )

    def complete_identity_cleanup(
        self, *, space_id: str, deletion_run_id: str, claim_id: str
    ) -> None:
        with self.pool.connection() as db, db.transaction():
            db.execute("set local lock_timeout='5s'; set local statement_timeout='60s'")
            move = db.execute(
                "select departing_user_id::text from argus_private.business_custody_moves where space_id=%s and deletion_run_id=%s for update",
                (space_id, deletion_run_id),
            ).fetchone()
            if not move:
                raise CustodyGraphError("business_custody_move_missing")
            run = db.execute(
                "select 1 from argus_private.account_deletion_runs where id=%s and claim_id=%s and claimed_until>clock_timestamp() for update",
                (deletion_run_id, claim_id),
            ).fetchone()
            if not run:
                raise CustodyGraphError("business_custody_claim_lost")
            if (
                move[0] is not None
                and db.execute(
                    "select 1 from auth.users where id=%s", (move[0],)
                ).fetchone()
            ):
                raise CustodyGraphError("business_custody_auth_not_deleted")
            if move[0] is not None and retained_dependencies(db, move[0]):
                raise CustodyGraphError("business_custody_retained_dependency")
            db.execute(
                "update argus_private.business_custody_objects set source_path=null where space_id=%s",
                (space_id,),
            )
            db.execute(
                "update argus_private.business_custody_moves set departing_user_id=null,claim_id=null,identity_cleaned_at=coalesce(identity_cleaned_at,clock_timestamp()) where space_id=%s",
                (space_id,),
            )
