"""Number ranges and their one reservation path. Callers already hold a live
grant and the Business's confirmed issuer."""

from __future__ import annotations

from datetime import date
from hashlib import sha256
from typing import Annotated
from uuid import UUID

from psycopg import Cursor
from pydantic import Field, StringConstraints, model_validator

from argus.domain.business import ledger
from argus.domain.business.authority import ActionError
from argus.domain.business.contracts.facts import Contract
from argus.domain.business.contracts.invoice_issuance import InvoiceKind
from argus.domain.business.fiscal_identity import filer_tax_id

from .issuance_policy import NUMBER_EXPIRES

Number = Annotated[str, Field(pattern=r"^E3[12][0-9]{10}$")]


class RangeInput(Contract):
    kind: InvoiceKind
    authorization_number: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)
    ]
    first_number: Number
    last_number: Number
    expires_on: date | None = None

    @model_validator(mode="after")
    def valid_bounds(self) -> RangeInput:
        if (
            not self.first_number.startswith(self.kind)
            or not self.last_number.startswith(self.kind)
            or self.first_number[3:] == "0000000000"
            or self.last_number < self.first_number
            or (self.kind in NUMBER_EXPIRES and self.expires_on is None)
        ):
            raise ValueError("invoice_range_invalid")
        return self


class NumberRange(RangeInput):
    id: UUID
    next_number: Number | None
    remaining: int


def _issuer_key(issuer: str) -> bytes:
    return sha256(filer_tax_id(issuer)[1].encode("ascii")).digest()


def _lock(db: Cursor, key: bytes, kind: InvoiceKind, *, create: bool = False) -> int:
    if create:
        db.execute(
            "insert into argus_private.business_invoice_series(issuer_key,kind)"
            " values(%s,%s) on conflict do nothing",
            (key, kind),
        )
    series = db.execute(
        "select last_reserved from argus_private.business_invoice_series"
        " where issuer_key=%s and kind=%s for update",
        (key, kind),
    ).fetchone()
    if series is None:
        raise ActionError("invalid_input", "invoice_range_unavailable")
    return series["last_reserved"]


# Only the lowest open range of an issuer and type offers a next number.
_WINDOW = """
select * from (
 select grants.*, case when available = min(available) over (partition by kind)
                       then available end as next_seq
 from (select r.*, case when (expires_on is null or expires_on >= %s)
                      and candidate <= last_seq then candidate end as available
from argus_private.business_invoice_ranges r
join argus_private.business_invoice_series s using (issuer_key, kind)
cross join lateral (select greatest(r.first_seq, s.last_reserved + 1) as candidate) n
where r.issuer_key=%s) grants
) w
"""


def _view(row: dict) -> NumberRange:
    kind = row["kind"]
    next_seq = row["next_seq"]
    return NumberRange(
        id=row["id"],
        kind=kind,
        authorization_number=row["authorization_number"],
        first_number=f"{kind}{row['first_seq']:010d}",
        last_number=f"{kind}{row['last_seq']:010d}",
        expires_on=row["expires_on"],
        next_number=f"{kind}{next_seq:010d}" if next_seq is not None else None,
        remaining=(row["last_seq"] - row["available"] + 1)
        if row["available"] is not None
        else 0,
    )


def add_range(db: Cursor, space_id: UUID, issuer: str, body: RangeInput) -> NumberRange:
    day = ledger.today()
    if body.expires_on is not None and body.expires_on < day:
        raise ActionError("invalid_input", "invoice_range_invalid")
    key = _issuer_key(issuer)
    last_reserved = _lock(db, key, body.kind, create=True)
    first, last = int(body.first_number[3:]), int(body.last_number[3:])
    # An overlap can be with another workspace's range. The answer never says so.
    if first <= last_reserved:
        raise ActionError("invalid_input", "invoice_range_invalid")
    row = db.execute(
        "insert into argus_private.business_invoice_ranges"
        " (space_id,issuer_key,kind,authorization_number,first_seq,last_seq,expires_on)"
        " values(%s,%s,%s,%s,%s,%s,%s) on conflict do nothing returning id",
        (
            space_id,
            key,
            body.kind,
            body.authorization_number,
            first,
            last,
            body.expires_on,
        ),
    ).fetchone()
    if row is None:
        raise ActionError("invalid_input", "invoice_range_invalid")
    return _view(db.execute(_WINDOW + " where id=%s", (day, key, row["id"])).fetchone())


def list_ranges(db: Cursor, space_id: UUID, issuer: str) -> tuple[NumberRange, ...]:
    rows = db.execute(
        _WINDOW + " where space_id=%s order by kind,first_seq",
        (ledger.today(), _issuer_key(issuer), space_id),
    ).fetchall()
    return tuple(_view(row) for row in rows)


def next_number(
    db: Cursor, space_id: UUID, issuer: str, kind: InvoiceKind, today: date
) -> tuple[int, date | None]:
    """The next free number and its expiry, or a refusal. It reserves nothing."""
    # When another workspace holds the lowest open range, this one is refused.
    row = db.execute(
        _WINDOW + " where kind=%s and space_id=%s and next_seq is not null",
        (today, _issuer_key(issuer), kind, space_id),
    ).fetchone()
    if row is None:
        raise ActionError("invalid_input", "invoice_range_unavailable")
    return row["next_seq"], row["expires_on"]


def reserve_number(
    db: Cursor, space_id: UUID, issuer: str, kind: InvoiceKind, today: date
) -> tuple[str, date | None]:
    """The next number and its expiry. The lock ends with the caller's transaction."""
    key = _issuer_key(issuer)
    _lock(db, key, kind)
    seq, expires_on = next_number(db, space_id, issuer, kind, today)
    db.execute(
        "update argus_private.business_invoice_series set last_reserved=%s"
        " where issuer_key=%s and kind=%s",
        (seq, key, kind),
    )
    return f"{kind}{seq:010d}", expires_on


def reclaim_number(
    db: Cursor, space_id: UUID, issuer: str, number: str, today: date
) -> tuple[str, date | None] | None:
    """A reserved number that was never used, while its range is still open."""
    row = db.execute(
        "select expires_on from argus_private.business_invoice_ranges"
        " where space_id=%s and issuer_key=%s and kind=%s"
        " and %s between first_seq and last_seq and (expires_on is null or expires_on>=%s)",
        (space_id, _issuer_key(issuer), number[:3], int(number[3:]), today),
    ).fetchone()
    return None if row is None else (number, row["expires_on"])
