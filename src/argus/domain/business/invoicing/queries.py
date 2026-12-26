from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Annotated, Literal
from uuid import UUID

from pydantic import BeforeValidator, Field

from argus.domain.business.contracts.authority import TrustedActor
from argus.domain.business.contracts.facts import Contract
from argus.domain.business.contracts.invoicing import (
    CustomerPage,
    InvoicePage,
    ListedCustomer,
    ListedInvoice,
)
from argus.domain.business.search import digits

from .issuance_policy import STAGES, TO_RESOLVE, Stage
from .issue_rows import LAST_ATTEMPT
from .operations import operations

if TYPE_CHECKING:
    from .store import Store


def _query_integer(value: object) -> object:
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        return int(value)
    return value


class CustomerQuery(Contract):
    page: int = Field(default=1, ge=1, le=1000000)
    page_size: Annotated[Literal[25, 50, 100], BeforeValidator(_query_integer)] = 25
    search: str = Field(default="", max_length=200)


class Query(CustomerQuery):
    currency: Literal["DOP", "USD", "EUR"] | None = None
    stage: Literal["all", "to_resolve", Stage] = "all"
    date_from: date | None = None
    date_to: date | None = None
    sort: Literal["newest", "oldest"] = "newest"


_SENT = " ".join(
    f"when f.state='{state}' then '{stage}'"
    for state, stage in STAGES.items()
    if stage != "draft"
)
STAGE = f"""case {_SENT}
        when o.id is null then 'draft'
        when exists(select 1 from public.business_fiscal_observations e where e.operation_id=o.id
          and (e.source='conflict' or (e.evidence->>'legal'<>'unreported' and e.evidence->>'legal'<>legal.value))) then 'uncertain'
        when legal.value in ('ACCEPTED','ACCEPTED_WITH_OBSERVATIONS') then 'issued'
        when legal.value='REJECTED' then 'rejected'
        when o.contact_token is not null and o.provider_id is null then 'uncertain'
        else 'processing' end"""

_NUMBER = "coalesce(f.number,o.number)"

# Each invoice with its current revision, its last attempt, its sandbox operation and that one's first legal answer.
CURRENT = f"""public.business_invoices i
 join public.business_invoice_revisions r on r.invoice_id=i.id and r.version=i.version
 {LAST_ATTEMPT}
 left join public.business_fiscal_operations o on o.id=i.operation_id
 left join lateral (select e.evidence->>'legal' as value from public.business_fiscal_observations e
   where e.operation_id=o.id and e.evidence->>'legal'<>'unreported' order by e.id limit 1) legal on true"""

_BASE = f"""
with base as (
 select i.*,r.id as revision_id,r.data,r.amounts,{_NUMBER} as number,
   case when f.state is not null then jsonb_build_object('state',f.state,'number',f.number,'diagnostic',f.diagnostic) end as issuance,
   {STAGE} as stage,
   coalesce((select max(e.id) from public.business_fiscal_observations e where e.operation_id=o.id),0) as evidence_version
 from {CURRENT}
 where i.space_id=%s
 and (%s::text is null or (pg_input_is_valid(r.data->>'issued_on','date') and r.data->>'issued_on'>=%s))
 and (%s::text is null or (pg_input_is_valid(r.data->>'issued_on','date') and r.data->>'issued_on'<=%s))
), filtered as (
 select * from base where (%s='all' or stage=any(%s))
 and (%s::text is null or data->>'currency'=%s)
 and (%s='' or position(lower(%s) in lower(concat_ws(' ',data->'customer_input'->>'name',data->>'notes',number,id::text)))>0)
)
"""


def invoices(
    store: Store,
    actor: TrustedActor,
    grant: UUID | None,
    query: Query,
    *,
    issuance_available: bool,
) -> InvoicePage:
    start = query.date_from.isoformat() if query.date_from else None
    end = query.date_to.isoformat() if query.date_to else None
    stages = sorted(TO_RESOLVE) if query.stage == "to_resolve" else [query.stage]
    args = (
        actor.space_id,
        start,
        start,
        end,
        end,
        query.stage,
        stages,
        query.currency,
        query.currency,
        query.search,
        query.search,
    )
    direction = "desc" if query.sort == "newest" else "asc"
    with store.transaction(actor, grant) as db:
        rows = db.execute(
            _BASE
            + f" select * from filtered order by created_at {direction},id {direction} limit %s offset %s",
            (*args, query.page_size, (query.page - 1) * query.page_size),
        ).fetchall()
        metadata = db.execute(
            _BASE
            + """
 select (select count(*) from filtered) as total,
 coalesce((select jsonb_object_agg(stage,n) from (select stage,count(*) n from base group by stage) c),'{}'::jsonb) as stage_counts,
 coalesce((select jsonb_agg(s) from (
  select data->>'currency' as currency,to_char(sum((amounts->>'total')::numeric),'FM999999999999999999990.00') as billed
  from filtered where stage='issued' group by data->>'currency' order by data->>'currency'
 ) s),'[]'::jsonb) as summaries,
 coalesce((select md5(string_agg(id::text||':'||version::text||':'||coalesce(operation_id::text,'')||':'||evidence_version::text||':'||coalesce(issuance::text,''),',' order by id)) from base),md5('')) as query_version
 """,
            args,
        ).fetchone()
        counts = metadata["stage_counts"]
        to_resolve = sum(counts.get(stage, 0) for stage in TO_RESOLVE)
        if to_resolve:
            counts["to_resolve"] = to_resolve
        sent = operations(db, rows)
        return InvoicePage(
            items=tuple(
                ListedInvoice(**store.invoice_fields(row, sent), issuance=row["issuance"])
                for row in rows
            ),
            page=query.page,
            page_size=query.page_size,
            issuance_available=issuance_available,
            **metadata,
        )


# One lookup per customer on the page; business_invoice_revisions_customer_issued_idx reads the newest first.
# A bare "stage = 'issued'" is estimated at 0.5%, so Postgres would read every invoice instead of stopping at one.
_LAST_INVOICE = f""" left join lateral (
 select jsonb_build_object('number',{_NUMBER},'issued_on',r.data->>'issued_on') as last_invoice
 from {CURRENT}
 where r.customer_id=page.id and i.space_id=page.space_id and coalesce({STAGE}='issued',false)
 order by r.data->>'issued_on' desc,{_NUMBER} desc limit 1
) last on true"""


def _name_or_phone(search: str) -> tuple[str, tuple[str, ...]]:
    """The customers whose name has this text or, for at least 3 digits and no
    letters, whose phone has them. Search owns what is equal text and what is a digit."""

    if not search.strip():
        return "", ()
    name = "argus_private.business_search_fold(data->>'name') like (select argus_private.business_search_pattern(%s))"
    if len(digits(search)) < 3 or any(character.isalpha() for character in search):
        return f" and {name}", (search,)
    phone = "position((select argus_private.business_search_digits(%s)) in argus_private.business_search_digits(data->>'phone'))>0"
    return f" and ({name} or {phone})", (search, search)


def customers(
    store: Store,
    actor: TrustedActor,
    grant: UUID | None,
    query: Query,
    archived: bool = False,
) -> CustomerPage:
    matches, terms = _name_or_phone(query.search)
    where = " from public.business_customers where space_id=%s and archived=%s" + matches
    args = (actor.space_id, archived, *terms)
    with store.transaction(actor, grant) as db:
        total = db.execute("select count(*) as n" + where, args).fetchone()["n"]
        rows = db.execute(
            "with page as materialized (select *"
            + where
            + " order by lower(data->>'name'),id limit %s offset %s)"
            + " select page.*,last.last_invoice from page"
            + _LAST_INVOICE
            + " order by lower(page.data->>'name'),page.id",
            (*args, query.page_size, (query.page - 1) * query.page_size),
        ).fetchall()
        return CustomerPage(
            items=tuple(
                ListedCustomer(
                    **store.customer_fields(row), last_invoice=row["last_invoice"]
                )
                for row in rows
            ),
            total=total,
            page=query.page,
            page_size=query.page_size,
        )
