from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Annotated, Literal
from uuid import UUID

from pydantic import BeforeValidator, Field

from argus.domain.business.contracts.authority import TrustedActor
from argus.domain.business.contracts.facts import Contract
from argus.domain.business.contracts.invoicing import (
    Currency,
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
    currency: Currency | None = None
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

# The number that a person sees: a send that did not go out shows none.
_NUMBER = "coalesce(case when f.state<>'not_sent' then f.number end,o.number)"

# Each invoice with its current revision, its last attempt, its sandbox operation and that one's first legal answer.
CURRENT = f"""public.business_invoices i
 join public.business_invoice_revisions r on r.invoice_id=i.id and r.version=i.version
 {LAST_ATTEMPT}
 left join public.business_fiscal_operations o on o.id=i.operation_id
 left join lateral (select e.evidence->>'legal' as value from public.business_fiscal_observations e
   where e.operation_id=o.id and e.evidence->>'legal'<>'unreported' order by e.id limit 1) legal on true"""

# The columns of the current revision that an invoice answers from. Nobody edits a
# draft while its send can count, so only a rejected send has a copy that differs.
LISTED = f"""r.id as revision_id,r.data,r.amounts,{STAGE} as stage,{_NUMBER} as number,
   case when f.state='rejected' then f.representation end as sent_copy"""


def _shown(sent: str, saved: str) -> str:
    return f"case when sent_copy is null then {saved} else sent_copy{sent} end"


# Each fact that a row shows: what the DGII rejected, and otherwise the saved draft.
_FACTS = {
    "customer_name": _shown("->'buyer'->>'name'", "data->'customer_input'->>'name'"),
    "issued_on": _shown("->>'issued_on'", "data->>'issued_on'"),
    "due_on": _shown(
        "->>'due_on'", "case when data->>'payment_type'='credit' then data->>'due_on' end"
    ),
    "total": _shown("->'totals'->>'total'", "amounts->>'total'"),
    "currency": _shown("->>'currency'", "data->>'currency'"),
}
ROW = "jsonb_build_object('number',number,{})".format(
    ",".join(f"'{name}',{fact}" for name, fact in _FACTS.items())
)


def _has_text(text: str) -> str:
    """SQL that is true when ``text`` has the search, its one value. Search owns
    how they compare: no case, no accents, and no mark with a special meaning."""

    return f"argus_private.business_search_fold({text}) like (select argus_private.business_search_pattern(%s))"


def _text_or_number(search: str) -> tuple[str, tuple[str, ...]]:
    """The condition and its values: the customer or the notes have this text or,
    when it is letters and digits, the number that the row shows has them."""

    if not search.strip():
        return "", ()
    text = _has_text(f"concat_ws(' ',{_FACTS['customer_name']},data->>'notes')")
    typed = "".join(search.upper().split())
    if not typed.isalnum():
        return f" and {text}", (search,)
    return f" and ({text} or position(%s in number)>0)", (search, typed)


def _listing(matches: str) -> str:
    """``base`` is each invoice of a Business in a period, and ``filtered`` is
    those that the stage, the currency and the search keep. Each filter reads
    the fact that the row shows."""

    issued_on, currency = _FACTS["issued_on"], _FACTS["currency"]
    return f"""
with base as (
 select * from (
  select i.id,i.space_id,i.version,i.operation_id,i.created_at,i.updated_at,{LISTED},
    case when f.state is not null then jsonb_build_object('state',f.state,'number',f.number,'diagnostic',f.diagnostic) end as issuance
  from {CURRENT}
  where i.space_id=%s) listed
 where (%s::text is null or (pg_input_is_valid({issued_on},'date') and {issued_on}>=%s))
 and (%s::text is null or (pg_input_is_valid({issued_on},'date') and {issued_on}<=%s))
), filtered as (
 select * from base where (%s='all' or stage=any(%s))
 and (%s::text is null or {currency}=%s){matches}
)
"""


def invoices(
    store: Store,
    actor: TrustedActor,
    grant: UUID | None,
    query: Query,
) -> InvoicePage:
    start = query.date_from.isoformat() if query.date_from else None
    end = query.date_to.isoformat() if query.date_to else None
    stages = sorted(TO_RESOLVE) if query.stage == "to_resolve" else [query.stage]
    matches, terms = _text_or_number(query.search)
    listing = _listing(matches)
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
        *terms,
    )
    direction = "desc" if query.sort == "newest" else "asc"
    with store.transaction(actor, grant) as db:
        order = f"order by created_at {direction},id {direction}"
        rows = db.execute(
            listing
            + " select id,space_id,version,operation_id,created_at,updated_at,revision_id,"
            f"data,amounts,stage,issuance,{ROW} as row"
            f" from (select * from filtered {order} limit %s offset %s) page {order}",
            (*args, query.page_size, (query.page - 1) * query.page_size),
        ).fetchall()
        metadata = db.execute(
            listing
            + """
 select (select count(*) from filtered) as total,
 coalesce((select jsonb_object_agg(stage,n) from (select stage,count(*) n from base group by stage) c),'{}'::jsonb) as stage_counts,
 coalesce((select jsonb_agg(s) from (
  select data->>'currency' as currency,to_char(sum((amounts->>'total')::numeric),'FM999999999999999999990.00') as billed
  from filtered where stage='issued' group by data->>'currency' order by data->>'currency'
 ) s),'[]'::jsonb) as summaries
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
    """The condition and its values: the name has this text or, when it has at least
    3 digits and no letters, the phone has them. Search owns how both compare."""

    if not search.strip():
        return "", ()
    name = _has_text("data->>'name'")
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
