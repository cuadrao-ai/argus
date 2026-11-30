"""Atomic receipt copying through the existing database pool."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from argus.api.public_excerpt_schemas import PUBLIC_EXCERPT_DOCUMENT_ADAPTER
from argus.api.schemas import Conversation
from argus.domain.public_excerpt_forks import (
    ForkError,
    carried_messages,
    fork_marker,
    resolve_fork_replay,
)


def fork_public_excerpt(
    pool: Any,
    *,
    user_id: str,
    public_id: str,
    request_id: str,
    language: str,
) -> tuple[Conversation, bool]:
    marker = fork_marker(user_id, request_id)
    with (
        pool.connection() as conn,
        conn.transaction(),
        conn.cursor(row_factory=dict_row) as cur,
    ):
        # Serialize receiver/request admission; message ownership follows signup.
        # The persisted request UUID survives that transfer, unlike the marker
        # derived from a previous owner ID. Keep the marker collision check
        # for existing rows, but never use it as the sole replay identity.
        cur.execute("select pg_advisory_xact_lock(hashtextextended(%s, 0))", (marker,))
        cur.execute(
            """select c.*, m.metadata as fork_metadata from public.messages m
            join public.conversations c on c.id=m.conversation_id
            where m.user_id=%s and c.user_id=%s
              and (m.id=%s or (m.role='user' and m.metadata @> %s))
            order by m.created_at, m.id""",
            (
                user_id,
                user_id,
                marker,
                Jsonb(
                    {
                        "shared_conversation": {
                            "request_id": request_id,
                            "turn_index": 0,
                        }
                    }
                ),
            ),
        )
        replay = resolve_fork_replay(
            (
                (
                    Conversation.model_validate({**row, "id": str(row["id"])}),
                    row["fork_metadata"],
                )
                for row in cur.fetchall()
            ),
            request_id=request_id,
            public_id=public_id,
        )
        if replay is not None:
            return replay, False
        # Source lock precedes snapshot lock, matching the delete/revoke trigger.
        cur.execute(
            "select source_conversation_id from public.public_excerpt_snapshots where public_id=%s",
            (public_id,),
        )
        source = cur.fetchone()
        if not source or source["source_conversation_id"] is None:
            raise ForkError("receipt_unavailable", 410)
        cur.execute(
            "select id from public.conversations where id=%s and deleted_at is null for share",
            (source["source_conversation_id"],),
        )
        if not cur.fetchone():
            raise ForkError("receipt_unavailable", 410)
        cur.execute(
            "select payload,created_at,revoked_at from public.public_excerpt_snapshots where public_id=%s for share",
            (public_id,),
        )
        snapshot = cur.fetchone()
        if not snapshot or snapshot["revoked_at"] is not None:
            raise ForkError("receipt_unavailable", 410)
        messages = carried_messages(
            PUBLIC_EXCERPT_DOCUMENT_ADAPTER.validate_python(snapshot["payload"]),
            snapshot_at=snapshot["created_at"],
            public_id=public_id,
            request_id=request_id,
        )
        cur.execute(
            """insert into public.conversations (user_id,title,title_source,language)
            values (%s,%s,%s,%s) returning *""",
            (user_id, "New idea", "system_default", language),
        )
        conversation = cur.fetchone()
        for index, message in enumerate(messages):
            cur.execute(
                """insert into public.messages (id,user_id,conversation_id,role,content,metadata,created_at)
                values (%s,%s,%s,%s,%s,%s,clock_timestamp())""",
                (
                    marker if index == 0 else str(uuid4()),
                    user_id,
                    conversation["id"],
                    message["role"],
                    message["content"],
                    Jsonb(message["metadata"]),
                ),
            )
        # Imported answers are visible history, but never owner-derived recents
        # previews or titles. Their own first follow-up writes ordinary activity.
        return Conversation.model_validate(
            {**conversation, "id": str(conversation["id"])}
        ), True
