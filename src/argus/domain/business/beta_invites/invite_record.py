"""The who-invited-whom record and beta admission, inside the caller's transaction.

Live sender and acceptor ids sit beside the anonymous row and are cleared on
account deletion. The sender reference is random and its mapping row goes with
the account, so counts and the invite chain survive and identify nobody.
"""

from __future__ import annotations

from datetime import datetime
from uuid import uuid4


def sender_ref(c, user_id: str) -> str:  # noqa: ANN001
    c.execute(
        "insert into public.invite_sender_refs(user_id) values(%s)"
        " on conflict (user_id) do nothing",
        (user_id,),
    )
    return str(
        c.execute(
            "select ref from public.invite_sender_refs where user_id=%s", (user_id,)
        ).fetchone()[0]
    )


def origin_of(c, user_id: str) -> str | None:  # noqa: ANN001
    row = c.execute(
        "select referral_id from public.beta_admissions where user_id=%s", (user_id,)
    ).fetchone()
    return str(row[0]) if row and row[0] is not None else None


def admission(c, user_id: str) -> str | None:  # noqa: ANN001
    row = c.execute(
        "select via from public.beta_admissions where user_id=%s", (user_id,)
    ).fetchone()
    return row[0] if row else None


def admit(c, user_id: str, via: str, referral_id: str | None, at: datetime) -> None:  # noqa: ANN001
    c.execute(
        "insert into public.beta_admissions(user_id,via,referral_id,admitted_at)"
        " values(%s,%s,%s,%s) on conflict (user_id) do nothing",
        (user_id, via, referral_id, at),
    )


def record_sent(
    c,  # noqa: ANN001
    *,
    kind: str,
    sender: str,
    at: datetime,
    beta_invitation_id: str,
) -> str:
    rid = str(uuid4())
    c.execute(
        "insert into public.invite_referrals(id,kind,beta_invitation_id,"
        "inviter_origin_id,sender_ref,sender_user_id,sent_at)"
        " values(%s,%s,%s,%s,%s,%s,%s)",
        (
            rid,
            kind,
            beta_invitation_id,
            origin_of(c, sender),
            sender_ref(c, sender),
            sender,
            at,
        ),
    )
    return rid
