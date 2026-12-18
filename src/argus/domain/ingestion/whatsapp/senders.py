"""Current memberships and Business setup for a person's WhatsApp link."""

from collections.abc import Callable
from dataclasses import dataclass

from psycopg import Connection

from argus.domain.business.access import AccessStore, GrantedSpace, PostgresAccessStore
from argus.domain.business.contracts.dgii import TaxId
from argus.domain.business.receipt_consent import BusinessReceiptConsentStore
from argus.domain.postgres_connection import BorrowedConnection


def preparing_businesses(access: AccessStore, person_id: str) -> tuple[GrantedSpace, ...]:
    return tuple(
        grant for grant in access.spaces_for(person_id) if "prepare" in grant.permissions
    )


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
            if (tax_id := self.tax_id(grant.space_id)) is not None
            and "prepare" in self.access.capabilities(grant.space_id, person_id)
            and self.reading_status(grant)["enabled"]
        )


def postgres_senders(db: Connection) -> SenderBusinesses:
    pool = BorrowedConnection(db)
    reading = BusinessReceiptConsentStore(pool)
    access = PostgresAccessStore(pool)

    def tax_id(space_id: str) -> TaxId | None:
        row = db.execute(
            "select business_tax_id_type, business_rnc from public.spaces"
            " where id=%s and business_rnc is not null for share",
            (space_id,),
        ).fetchone()
        return TaxId(type=row[0], value=row[1]) if row else None

    def reading_status(grant: GrantedSpace) -> dict:
        # The receipt store takes its storage partition from the grant.
        return reading.status_on_connection(db, grant.space_id, grant.owner_id, lock=True)

    return SenderBusinesses(access, tax_id, reading_status)


def eligibility_state_sql(person: str) -> str:
    """Every stored fact ``with_tax_ids`` reads for the person in the SQL
    expression ``person``, as one text: the person, their Businesses, each
    one's grants and its reading setting. No Business becomes or stops being
    eligible while the text stays the same. A fact eligibility starts to read
    is added here."""

    return (
        "(select coalesce(string_agg(row(s.id,s.kind,s.closed_at,s.business_rnc,"
        "s.business_tax_id_type,s.created_by,s.current_owner_id,"
        "(select string_agg(row(g.id,g.grantee_id,g.business_role,g.capabilities,"
        "g.created_at,g.revoked_at,g.expires_at,g.expires_at<=clock_timestamp())::text,"
        "',' order by g.id) from public.business_client_grants g where g.space_id=s.id),"
        "(select row(c.id,c.owner_id,c.consented_at,c.revoked_at)::text"
        " from public.business_receipt_reading_consents c where c.space_id=s.id"
        " order by c.consented_at desc,c.id desc limit 1))::text,';' order by s.id),'')"
        "||(select coalesce(u.is_anonymous,false)::text from auth.users u"
        f" where u.id={person})"
        " from public.spaces s where s.id in (select m.space_id"
        f" from public.business_client_grants m where m.grantee_id={person}))"
    )
