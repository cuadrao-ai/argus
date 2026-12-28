"""What closes a person's account, as SQL over their ``auth.users`` row.

The web session reads each fact and answers for each one
(``argus.api.request_identity``). A channel with no session asks
``account_open_sql``. This module imports nothing, so both can read it.
"""

from __future__ import annotations

ACCOUNT_EMAIL = "lower(btrim(u.email))"
ACCOUNT_ROWS = (
    "auth.users as u left join public.private_alpha_allowlist as a"
    f" on a.email = {ACCOUNT_EMAIL}"
)

#: A deletion run names its user only while it is in flight. An account with no
#: allowlist entry is not closed: a Business may have invited that person.
ACCOUNT_CLOSED_BY = {
    "placeholder": "exists (select 1 from argus_private.account_placeholders as p"
    " where p.id = u.id)",
    "deletion_in_flight": "exists (select 1 from argus_private.account_deletion_runs as r"
    " where r.user_id = u.id)",
    "soft_deleted": "u.deleted_at is not null",
    "banned": "coalesce(u.banned_until > clock_timestamp(), false)",
    "anonymous": "coalesce(u.is_anonymous,false)",
    "disabled": "a.disabled_at is not null",
}


def account_open_sql(person_sql: str) -> str:
    """The condition that the account ``person_sql`` names exists and nothing closes it."""

    closed = " or ".join(ACCOUNT_CLOSED_BY.values())
    return f"exists (select 1 from {ACCOUNT_ROWS} where u.id = {person_sql} and not ({closed}))"
