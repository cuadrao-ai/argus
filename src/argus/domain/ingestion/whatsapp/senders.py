"""Current memberships and Business setup for a person's WhatsApp link."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import TypeVar

from psycopg import Connection

from argus.domain.business.access import AccessStore, GrantedSpace
from argus.domain.business.authority import (
    ActionError,
    Authorization,
    member_authorizations,
)
from argus.domain.business.contracts.dgii import TaxId
from argus.domain.business.receipt_consent import (
    BusinessReceiptConsentStore,
    current_reading_permissions,
)
from argus.domain.business.transactions import whatsapp_uploader
from argus.domain.postgres_connection import BorrowedConnection


def preparing_businesses(access: AccessStore, person_id: str) -> tuple[GrantedSpace, ...]:
    return tuple(
        grant for grant in access.spaces_for(person_id) if "prepare" in grant.permissions
    )


_Grant = TypeVar("_Grant")
_Reading = TypeVar("_Reading")


def takes_files(
    tax_id: Callable[[], TaxId | None],
    prepares: Callable[[], _Grant | None],
    reading: Callable[[], _Reading | None],
) -> tuple[TaxId, _Grant, _Reading] | None:
    """The one rule for a Business that takes a sender's files: its RNC is
    saved, the sender may prepare there, and its reading is on. Each owner
    answers for itself, and is asked only once the ones before it agreed.
    The three answers, or None when one of them is no."""
    if (saved := tax_id()) is None or not (grant := prepares()):
        return None
    return (saved, grant, on) if (on := reading()) else None


@dataclass(frozen=True)
class SenderBusinesses:
    access: AccessStore
    tax_id: Callable[[str], TaxId | None]
    reading_status: Callable[[GrantedSpace], dict]

    def eligible_businesses(self, person_id: str) -> tuple[GrantedSpace, ...]:
        return tuple(grant for grant, _ in self.with_tax_ids(person_id))

    def with_tax_ids(self, person_id: str) -> tuple[tuple[GrantedSpace, TaxId], ...]:
        return tuple(
            (grant, tax_id)
            for grant in preparing_businesses(self.access, person_id)
            if (tax_id := self._takes(grant, person_id)) is not None
        )

    def _takes(self, grant: GrantedSpace, person_id: str) -> TaxId | None:
        taken = takes_files(
            lambda: self.tax_id(grant.space_id),
            lambda: "prepare" in self.access.capabilities(grant.space_id, person_id),
            lambda: self.reading_status(grant)["enabled"],
        )
        return taken[0] if taken else None


_TAX_ID = (
    "select business_tax_id_type, business_rnc from public.spaces"
    " where id=%s and business_rnc is not null for share"
)


def _saved_tax_id(row: tuple | None) -> TaxId | None:
    return TaxId(type=row[0], value=row[1]) if row else None


@dataclass(frozen=True)
class PostgresSenders:
    db: Connection

    def eligible_businesses(self, person_id: str) -> tuple[GrantedSpace, ...]:
        return tuple(grant for grant, _ in self.with_tax_ids(person_id))

    def with_tax_ids(self, person_id: str) -> tuple[tuple[GrantedSpace, TaxId], ...]:
        grants = []
        for space, (tax, proof) in taking_files(self.db, person_id).items():
            context = proof.sender.context
            grants.append((GrantedSpace(
                space, context.space_name, str(context.grant_id), proof.owner_id, (),
                grantee_id=person_id, current_owner_id=context.current_owner_id,
                business_role=context.business_role, tax_id=tax,
            ), tax))
        return tuple(grants)


def postgres_senders(db: Connection) -> PostgresSenders:
    return PostgresSenders(db)


@dataclass(frozen=True)
class Assignable:
    """A sender's proof for one Business, held until the transaction ends."""

    sender: Authorization
    owner_id: str
    consent_id: str


def assignable(db: Connection, person_id: str, space_id: str) -> Assignable | None:
    """``takes_files`` asked of one Business, with what the assignment keeps
    of each answer; no other Business of the sender is read. The RNC is asked
    before the grant and read after it, so on a pipeline both cost one round
    trip."""

    saved = db.execute(_TAX_ID, (space_id,))
    try:
        sender = whatsapp_uploader(db, person_id, space_id)
    except ActionError:
        sender = None
    consent = BusinessReceiptConsentStore(BorrowedConnection(db))
    taken = takes_files(
        lambda: _saved_tax_id(saved.fetchone()),
        lambda: sender,
        lambda: consent.held_under(db, sender),
    )
    if taken is None:
        return None
    _, sender, consent_id = taken
    return Assignable(sender, sender.context.owner_id, consent_id)


def taking_files(db: Connection, person_id: str) -> dict[str, tuple[TaxId, Assignable]]:
    proofs = {
        space: proof for space, proof in member_authorizations(db, person_id).items()
        if "prepare" in proof.permissions
    }
    if not proofs:
        return {}
    taxes = {
        space: _saved_tax_id(row)
        for space, *row in db.execute(
            "select id::text,business_tax_id_type,business_rnc from public.spaces"
            " where id=any(%s::uuid[]) and business_rnc is not null",
            (list(proofs),),
        ).fetchall()
    }
    consents = current_reading_permissions(db, list(taxes))
    found = {}
    for space, proof in proofs.items():
        taken = takes_files(lambda space=space: taxes.get(space), lambda proof=proof: proof,
                           lambda space=space: consents.get(space))
        if taken:
            tax, grant, consent = taken
            found[space] = tax, Assignable(grant, grant.context.owner_id, consent)
    return found
