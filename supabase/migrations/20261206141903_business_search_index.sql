begin;

set local lock_timeout = '5s';
set local statement_timeout = '120s';

-- One GIN index can lead with space_id only through btree_gin. Without it the
-- trigram index is shared by every Business, and a short word reads every
-- Business's matches before the space filter drops them.
create extension if not exists btree_gin with schema extensions;

-- One row per findable record of a Business. It holds stored facts only: what
-- a search matches, and the ids that open the record. The title, the Bandeja
-- label and the 606 answers stay with their owners and are read for the rows
-- a search shows.
create table public.business_search_index (
    space_id uuid not null references public.spaces(id) on delete cascade,
    kind text not null check (kind in (
        'expenses', 'ventas', 'documents', 'accounts', 'email_deliveries', 'email_senders'
    )),
    record_id uuid not null,
    draft_id uuid,
    receipt_id uuid,
    expense_id uuid,
    amount numeric,
    amount_minor bigint,
    currency text,
    occurred_on date,
    rnc text,
    ncf text,
    ecf text,
    fiscal_digits text[] not null default '{}',
    folded text not null,
    note text,
    note_folded text,
    sender text,
    received_at timestamptz,
    primary key (kind, record_id)
);

create index business_search_index_space_kind
    on public.business_search_index (space_id, kind);
create index business_search_index_words
    on public.business_search_index using gin (space_id, folded extensions.gin_trgm_ops);
create index business_search_index_note_words
    on public.business_search_index using gin (space_id, note_folded extensions.gin_trgm_ops)
    where note_folded is not null;
create index business_search_index_fiscal_digits
    on public.business_search_index using gin (space_id, fiscal_digits)
    where fiscal_digits <> '{}';
create index business_search_index_amount
    on public.business_search_index (space_id, amount) where amount is not null;
create index business_search_index_amount_minor
    on public.business_search_index (space_id, amount_minor) where amount_minor is not null;

alter table public.business_search_index enable row level security;
revoke all on table public.business_search_index from public, anon, authenticated;
grant select, insert, delete, update on table public.business_search_index to service_role;

-- Text as a search compares it: no case, no accents, one space between
-- words. The index has no other definition of this: the view folds the text
-- it stores, and search_index.find folds a query's terms, both through here.
create function argus_private.business_search_fold(value text) returns text
language sql immutable parallel safe set search_path = '' as $$
    select btrim(regexp_replace(
        replace(
            lower(regexp_replace(
                normalize(value, NFKD),
                '[̀-ͯ᪰-᫿᷀-᷿⃐-⃿゙゚︠-︯]', '', 'g'
            )),
            'ß', 'ss'
        ),
        '\s+', ' ', 'g'
    ))
$$;

-- The LIKE pattern that finds a query term anywhere in folded text, read
-- literally. Null, which matches nothing, for a term that folds to nothing.
create function argus_private.business_search_pattern(term text) returns text
language sql immutable parallel safe set search_path = '' as $$
    select '%' || replace(replace(replace(
        nullif(argus_private.business_search_fold(term), ''),
        '\', '\\'), '%', '\%'), '_', '\_') || '%'
$$;

-- The digits of a fiscal number, for the view and for a query alike.
create function argus_private.business_search_digits(value text) returns text
language sql immutable parallel safe set search_path = '' as $$
    select nullif(regexp_replace(value, '[^0-9]', '', 'g'), '')
$$;

-- The value of a fact a person or a read stated; null for an unknown one.
create function argus_private.business_search_known(fact jsonb) returns text
language sql immutable parallel safe set search_path = '' as $$
    select case when fact->>'state' = 'known' then nullif(fact->>'value', '') end
$$;

-- The one definition of an index row. The triggers, the backfill below and
-- scripts/ops/rebuild_business_search_index.py all read it.
create view argus_private.business_search_projection
with (security_invoker = true) as
select
    c.owner_space_id as space_id,
    'documents'::text as kind,
    c.id as record_id,
    e.id as draft_id,
    c.id as receipt_id,
    e.activity_id as expense_id,
    case when pg_input_is_valid(f.amount, 'numeric') then f.amount::numeric end as amount,
    null::bigint as amount_minor,
    f.currency,
    case when pg_input_is_valid(f.occurred_on, 'date') then f.occurred_on::date end as occurred_on,
    f.rnc,
    f.ncf,
    f.ecf,
    array_remove(array[
        argus_private.business_search_digits(f.rnc),
        argus_private.business_search_digits(f.ncf),
        argus_private.business_search_digits(f.ecf)
    ], null) as fiscal_digits,
    argus_private.business_search_fold(concat_ws(' ',
        nullif(f.counterparty, ''), nullif(d.draft->>'filename', ''), f.amount
    )) as folded,
    f.note,
    argus_private.business_search_fold(f.note) as note_folded,
    null::text as sender,
    c.created_at as received_at
from public.financial_source_connections c
join public.financial_document_extractions d
    on d.connection_id = c.id and d.user_id = c.user_id
-- The one Business draft this upload is linked to speaks for it. An upload
-- linked to several drafts, or to none, is found by its file name alone.
left join lateral (
    select min(x.draft_id::text)::uuid as draft_id
    from (
        select distinct l.draft_id
        from public.business_sources s
        join public.business_draft_sources l
            on l.source_id = s.id and l.space_id = s.space_id
        join public.financial_import_events b
            on b.id = l.draft_id and b.owner_space_id = l.space_id
        where s.space_id = c.owner_space_id and s.connection_id = c.id
            and b.user_id = c.user_id and b.resolution ? 'business'
    ) x
    having count(*) = 1
) one on true
left join public.financial_import_events e on e.id = one.draft_id
left join lateral (
    select
        e.resolution->'business'->'facts'->'counterparty'->>'value' as counterparty,
        argus_private.business_search_known(e.resolution->'business'->'facts'->'amount') as amount,
        argus_private.business_search_known(e.resolution->'business'->'facts'->'currency') as currency,
        argus_private.business_search_known(e.resolution->'business'->'facts'->'occurred_on') as occurred_on,
        argus_private.business_search_known(e.resolution->'business'->'facts'->'fiscal'->'rnc') as rnc,
        argus_private.business_search_known(e.resolution->'business'->'facts'->'fiscal'->'ncf') as ncf,
        argus_private.business_search_known(e.resolution->'business'->'facts'->'fiscal'->'ecf') as ecf,
        nullif(e.resolution->>'current_note', '') as note
) f on true
where c.owner_space_id is not null
    and c.source = 'statement'
    and c.status <> 'disconnected'
    -- A supporting file nothing else holds is no document of its own.
    and not exists (
        select 1 from public.business_sources s
        where s.space_id = c.owner_space_id and s.connection_id = c.id
            and s.kind = 'attachment'
            and s.source_key = 'supporting:' || s.connection_id::text
            and not exists (
                select 1 from public.business_sources o
                where o.space_id = s.space_id and o.connection_id = s.connection_id
                    and o.id <> s.id
            )
            and not exists (
                select 1 from public.financial_import_observations o
                where o.connection_id = s.connection_id
            )
    )
    -- An email kept whole is found as its delivery, never as a document.
    and not exists (
        select 1 from public.business_email_deliveries m
        where m.original_document_id = c.id
            and exists (
                select 1 from public.business_email_parts p
                where p.delivery_id = m.id and p.state = 'captured'
            )
    )
union all
select
    coalesce(r.owner_space_id, a.owner_space_id),
    case g.kind when 'expense' then 'expenses' else 'ventas' end,
    g.id,
    e.id,
    files.receipt_id,
    g.id,
    null::numeric,
    abs(v.amount_minor),
    coalesce(r.currency, a.currency),
    (v.as_of at time zone v.as_of_zone)::date,
    f.rnc,
    f.ncf,
    f.ecf,
    array_remove(array[
        argus_private.business_search_digits(f.rnc),
        argus_private.business_search_digits(f.ncf),
        argus_private.business_search_digits(f.ecf)
    ], null),
    argus_private.business_search_fold(concat_ws(' ',
        -- A record with a draft is named by its draft, never by its money note.
        case when e.id is null then nullif(v.details->>'note', '')
            else nullif(f.counterparty, '') end,
        files.filenames,
        g.kind,
        nullif(v.details->>'category_id', ''),
        nullif(v.details->>'source_id', '')
    )),
    f.note,
    argus_private.business_search_fold(f.note),
    null::text,
    null::timestamptz
from public.financial_activity_groups g
join lateral (
    select m.record_id, m.record_owner_id, m.record_revision
    from public.financial_activity_memberships m
    where m.activity_id = g.id and m.user_id = g.user_id
        and m.activity_revision = g.current_revision
    order by (m.role = 'destination'), m.record_id
    limit 1
) m on true
join public.financial_records r on r.id = m.record_id and r.user_id = m.record_owner_id
join public.financial_record_revisions v
    on v.record_id = r.id and v.user_id = r.user_id and v.revision = m.record_revision
left join public.financial_accounts a on a.id = r.account_id and a.user_id = r.user_id
left join public.financial_import_events e
    on e.user_id = g.user_id and e.activity_id = g.id and e.resolution ? 'business'
left join lateral (
    select
        string_agg(nullif(d.draft->>'filename', ''), ' ' order by s.id) as filenames,
        case when count(distinct s.connection_id) = 1
            then min(s.connection_id::text)::uuid end as receipt_id
    from public.business_draft_sources l
    join public.business_sources s on s.id = l.source_id and s.space_id = l.space_id
    left join public.financial_document_extractions d on d.connection_id = s.connection_id
    where l.draft_id = e.id and l.space_id = e.owner_space_id
        and s.connection_id is not null
        and not (s.kind = 'attachment'
            and s.source_key = 'supporting:' || s.connection_id::text)
) files on true
left join lateral (
    select
        e.resolution->'business'->'facts'->'counterparty'->>'value' as counterparty,
        argus_private.business_search_known(e.resolution->'business'->'facts'->'fiscal'->'rnc') as rnc,
        argus_private.business_search_known(e.resolution->'business'->'facts'->'fiscal'->'ncf') as ncf,
        argus_private.business_search_known(e.resolution->'business'->'facts'->'fiscal'->'ecf') as ecf,
        nullif(e.resolution->>'current_note', '') as note
) f on true
where g.kind in ('expense', 'income')
    and g.reversed_at is null
    and coalesce(r.owner_space_id, a.owner_space_id) is not null
union all
select
    a.owner_space_id, 'accounts', a.id, null, null, null, null, null, a.currency, null,
    null, null, null, '{}',
    argus_private.business_search_fold(concat_ws(' ', nullif(a.nickname, ''), a.type, a.currency)),
    null, null, null, null
from public.financial_accounts a
where a.owner_space_id is not null
union all
select
    m.space_id, 'email_deliveries', m.id, null, null, null, null, null, null, null,
    null, null, null, '{}',
    argus_private.business_search_fold(concat_ws(' ', nullif(m.sender, ''), nullif(m.subject, ''))),
    null, null, m.sender, m.received_at
from public.business_email_deliveries m
where m.space_id is not null
union all
select
    s.space_id, 'email_senders', s.id, null, null, null, null, null, null, null,
    null, null, null, '{}',
    argus_private.business_search_fold(s.value),
    null, null, null, null
from public.business_email_senders s;

revoke all on argus_private.business_search_projection from public, anon, authenticated;

-- Make one record's row equal to its projection: written, changed or removed.
-- A failure here never refuses the write that fired it; the row stays as it
-- was and the rebuild script repairs it.
create function argus_private.business_search_refresh(p_kind text, p_record uuid)
returns void language plpgsql security definer set search_path = '' as $$
begin
    if p_record is null then
        return;
    end if;
    -- Two writers of one record take turns: the second reads the projection
    -- only after the first has committed, so it never writes back old facts.
    perform pg_advisory_xact_lock(
        hashtextextended('business_search:' || p_kind || ':' || p_record::text, 0)
    );
    with fresh as (
        select * from argus_private.business_search_projection
        where kind = p_kind and record_id = p_record
    ), gone as (
        delete from public.business_search_index i
        where i.kind = p_kind and i.record_id = p_record
            and not exists (select 1 from fresh)
    )
    insert into public.business_search_index as i
    select * from fresh
    on conflict (kind, record_id) do update set
        space_id = excluded.space_id,
        draft_id = excluded.draft_id,
        receipt_id = excluded.receipt_id,
        expense_id = excluded.expense_id,
        amount = excluded.amount,
        amount_minor = excluded.amount_minor,
        currency = excluded.currency,
        occurred_on = excluded.occurred_on,
        rnc = excluded.rnc,
        ncf = excluded.ncf,
        ecf = excluded.ecf,
        fiscal_digits = excluded.fiscal_digits,
        folded = excluded.folded,
        note = excluded.note,
        note_folded = excluded.note_folded,
        sender = excluded.sender,
        received_at = excluded.received_at
    where (i.*) is distinct from (excluded.*);
exception when others then
    if sqlstate like '40%' then
        raise;
    end if;
    raise warning 'business_search_refresh % % failed: %', p_kind, p_record, sqlstate;
end;
$$;

-- An expense and a venta share their activity id, and a refresh finds no
-- projection under the kind the record does not have.
create function argus_private.business_search_refresh_activity(p_activity uuid)
returns void language sql security definer set search_path = '' as $$
    select argus_private.business_search_refresh('expenses', p_activity),
        argus_private.business_search_refresh('ventas', p_activity)
$$;

-- Every row a draft speaks for: its documents and the record it approved.
create function argus_private.business_search_refresh_draft(p_draft uuid, p_activity uuid)
returns void language plpgsql security definer set search_path = '' as $$
begin
    perform argus_private.business_search_refresh('documents', s.connection_id)
    from public.business_draft_sources l
    join public.business_sources s on s.id = l.source_id and s.space_id = l.space_id
    where l.draft_id = p_draft and s.connection_id is not null;
    if p_activity is not null then
        perform argus_private.business_search_refresh_activity(p_activity);
    end if;
end;
$$;

create function argus_private.business_search_on_connection() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
    perform argus_private.business_search_refresh('documents', coalesce(new.id, old.id));
    return null;
end;
$$;

create function argus_private.business_search_on_extraction() returns trigger
language plpgsql security definer set search_path = '' as $$
declare
    upload uuid := coalesce(new.connection_id, old.connection_id);
begin
    if tg_op = 'UPDATE'
        and old.user_id = new.user_id
        and (old.draft->>'filename') is not distinct from (new.draft->>'filename')
    then
        return null;
    end if;
    perform argus_private.business_search_refresh('documents', upload);
    -- A record's row carries its files' names.
    perform argus_private.business_search_refresh_activity(e.activity_id)
    from public.business_sources s
    join public.business_draft_sources l on l.source_id = s.id and l.space_id = s.space_id
    join public.financial_import_events e on e.id = l.draft_id
    where s.connection_id = upload and e.activity_id is not null;
    return null;
end;
$$;

create function argus_private.business_search_on_source() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
    perform argus_private.business_search_refresh('documents', u.upload)
    from (
        select distinct upload
        from unnest(array[old.connection_id, new.connection_id]) upload
    ) u;
    -- A record's row carries its files. A source is linked after it is
    -- written and unlinked before it goes, so only a change reaches a record.
    if tg_op = 'UPDATE' then
        perform argus_private.business_search_refresh_activity(e.activity_id)
        from public.business_draft_sources l
        join public.financial_import_events e on e.id = l.draft_id
        where l.source_id = new.id and e.activity_id is not null;
    end if;
    return null;
end;
$$;

create function argus_private.business_search_on_draft_source() returns trigger
language plpgsql security definer set search_path = '' as $$
declare
    draft uuid := coalesce(new.draft_id, old.draft_id);
    source uuid := coalesce(new.source_id, old.source_id);
begin
    perform argus_private.business_search_refresh('documents', s.connection_id)
    from public.business_sources s
    where s.id = source and s.connection_id is not null;
    perform argus_private.business_search_refresh_activity(e.activity_id)
    from public.financial_import_events e
    where e.id = draft and e.activity_id is not null;
    return null;
end;
$$;

create function argus_private.business_search_on_draft() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
    if tg_op = 'UPDATE'
        and old.activity_id is not distinct from new.activity_id
        and old.user_id = new.user_id
        and old.owner_space_id is not distinct from new.owner_space_id
        and (old.resolution->'business'->'facts') is not distinct from (new.resolution->'business'->'facts')
        and (old.resolution->>'current_note') is not distinct from (new.resolution->>'current_note')
    then
        return null;
    end if;
    if tg_op <> 'INSERT' then
        perform argus_private.business_search_refresh_draft(old.id, old.activity_id);
    end if;
    if tg_op <> 'DELETE' then
        perform argus_private.business_search_refresh_draft(new.id, new.activity_id);
    end if;
    return null;
end;
$$;

create function argus_private.business_search_on_observation() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
    -- Only a supporting file's standing depends on an observation.
    perform argus_private.business_search_refresh('documents', u.upload)
    from (
        select distinct upload
        from unnest(array[old.connection_id, new.connection_id]) upload
    ) u
    where exists (
        select 1 from public.business_sources s where s.connection_id = u.upload
    );
    return null;
end;
$$;

create function argus_private.business_search_on_email_delivery() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
    perform argus_private.business_search_refresh('email_deliveries', coalesce(new.id, old.id));
    if tg_op <> 'INSERT' then
        perform argus_private.business_search_refresh('documents', old.original_document_id);
    end if;
    if tg_op <> 'DELETE' then
        perform argus_private.business_search_refresh('documents', new.original_document_id);
    end if;
    return null;
end;
$$;

create function argus_private.business_search_on_email_part() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
    perform argus_private.business_search_refresh('documents', m.original_document_id)
    from public.business_email_deliveries m
    where m.id in (old.delivery_id, new.delivery_id)
        and m.original_document_id is not null;
    return null;
end;
$$;

create function argus_private.business_search_on_email_sender() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
    perform argus_private.business_search_refresh('email_senders', coalesce(new.id, old.id));
    return null;
end;
$$;

-- Every record a money row stands in. The owner leads the only index that
-- finds a membership by its record; a money row whose owner changes is still
-- held by its old owner's membership, so both owners are asked.
create function argus_private.business_search_refresh_record(p_owners uuid[], p_record uuid)
returns void language plpgsql security definer set search_path = '' as $$
begin
    perform argus_private.business_search_refresh_activity(m.activity_id)
    from (
        select distinct m.activity_id
        from public.financial_activity_memberships m
        where m.record_owner_id = any(p_owners) and m.record_id = p_record
    ) m;
end;
$$;

create function argus_private.business_search_on_account() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
    perform argus_private.business_search_refresh('accounts', coalesce(new.id, old.id));
    -- A record with no currency or Business of its own takes its account's.
    if tg_op = 'UPDATE' and (
        old.currency is distinct from new.currency
        or old.owner_space_id is distinct from new.owner_space_id
        or old.user_id <> new.user_id
    ) then
        perform argus_private.business_search_refresh_record(array[r.user_id], r.id)
        from public.financial_records r
        where r.account_id = new.id;
    end if;
    return null;
end;
$$;

create function argus_private.business_search_on_record() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
    perform argus_private.business_search_refresh_record(
        array[old.user_id, new.user_id], new.id
    );
    return null;
end;
$$;

create function argus_private.business_search_on_record_revision() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
    perform argus_private.business_search_refresh_record(
        array[old.user_id, new.user_id], r.record_id
    )
    from (
        select distinct record_id
        from unnest(array[old.record_id, new.record_id]) record_id
    ) r;
    return null;
end;
$$;

create function argus_private.business_search_on_activity() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
    perform argus_private.business_search_refresh_activity(coalesce(new.id, old.id));
    return null;
end;
$$;

create function argus_private.business_search_on_membership() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
    perform argus_private.business_search_refresh_activity(
        coalesce(new.activity_id, old.activity_id)
    );
    return null;
end;
$$;

revoke all on function
    argus_private.business_search_fold(text),
    argus_private.business_search_pattern(text),
    argus_private.business_search_digits(text),
    argus_private.business_search_known(jsonb),
    argus_private.business_search_refresh(text, uuid),
    argus_private.business_search_refresh_activity(uuid),
    argus_private.business_search_refresh_draft(uuid, uuid),
    argus_private.business_search_on_connection(),
    argus_private.business_search_on_extraction(),
    argus_private.business_search_on_source(),
    argus_private.business_search_on_draft_source(),
    argus_private.business_search_on_draft(),
    argus_private.business_search_on_observation(),
    argus_private.business_search_on_email_delivery(),
    argus_private.business_search_on_email_part(),
    argus_private.business_search_on_email_sender(),
    argus_private.business_search_refresh_record(uuid[], uuid),
    argus_private.business_search_on_account(),
    argus_private.business_search_on_record(),
    argus_private.business_search_on_record_revision(),
    argus_private.business_search_on_activity(),
    argus_private.business_search_on_membership()
from public, anon, authenticated;
-- search_index.find folds a query's terms and digits as the view does.
grant execute on function
    argus_private.business_search_fold(text),
    argus_private.business_search_pattern(text),
    argus_private.business_search_digits(text)
to service_role;

-- Each trigger names every column the projection reads from its table, bar
-- the primary key. A lease, a renewal or a read's progress changes none of
-- these columns, so the hot updates of a read fire nothing.
create trigger business_search_connection
after insert or delete or update of source, status, owner_space_id, user_id, created_at
on public.financial_source_connections
for each row execute function argus_private.business_search_on_connection();

create trigger business_search_extraction
after insert or delete or update of draft, user_id
on public.financial_document_extractions
for each row execute function argus_private.business_search_on_extraction();

create trigger business_search_source
after insert or delete or update of space_id, connection_id, kind, source_key
on public.business_sources
for each row execute function argus_private.business_search_on_source();

create trigger business_search_draft_source
after insert or delete or update of space_id on public.business_draft_sources
for each row execute function argus_private.business_search_on_draft_source();

create trigger business_search_draft
after insert or delete or update of resolution, activity_id, owner_space_id, user_id
on public.financial_import_events
for each row execute function argus_private.business_search_on_draft();

create trigger business_search_observation
after insert or delete or update of connection_id
on public.financial_import_observations
for each row execute function argus_private.business_search_on_observation();

create trigger business_search_email_delivery
after insert or delete or update of space_id, sender, subject, original_document_id, received_at
on public.business_email_deliveries
for each row execute function argus_private.business_search_on_email_delivery();

create trigger business_search_email_part
after insert or delete or update of state, delivery_id
on public.business_email_parts
for each row execute function argus_private.business_search_on_email_part();

create trigger business_search_email_sender
after insert or delete or update of value, space_id
on public.business_email_senders
for each row execute function argus_private.business_search_on_email_sender();

create trigger business_search_account
after insert or delete or update of nickname, type, currency, owner_space_id, user_id
on public.financial_accounts
for each row execute function argus_private.business_search_on_account();

-- A record and its revision are written before the membership that puts them
-- in an activity, so only a later change to one needs its own refresh.
create trigger business_search_record
after update of account_id, owner_space_id, currency, user_id
on public.financial_records
for each row execute function argus_private.business_search_on_record();

create trigger business_search_record_revision
after update of record_id, revision, amount_minor, as_of, as_of_zone, details, user_id
on public.financial_record_revisions
for each row execute function argus_private.business_search_on_record_revision();

create trigger business_search_activity
after insert or delete or update of kind, current_revision, reversed_at, user_id
on public.financial_activity_groups
for each row execute function argus_private.business_search_on_activity();

create trigger business_search_membership
after insert or delete or update on public.financial_activity_memberships
for each row execute function argus_private.business_search_on_membership();

insert into public.business_search_index
select * from argus_private.business_search_projection;

commit;
