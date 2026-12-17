begin;

set local lock_timeout = '5s';

create table public.business_receipt_documents (
    space_id uuid not null,
    parent_draft_id uuid not null,
    document_index integer not null check (document_index >= 1),
    child_draft_id uuid not null unique,
    primary key (parent_draft_id, document_index),
    check (parent_draft_id <> child_draft_id),
    foreign key (parent_draft_id, space_id)
        references public.financial_import_events(id, owner_space_id) on delete cascade,
    foreign key (child_draft_id, space_id)
        references public.financial_import_events(id, owner_space_id) on delete cascade
);

create index business_receipt_documents_space_idx on public.business_receipt_documents(space_id);

alter table public.business_receipt_documents enable row level security;
revoke all on public.business_receipt_documents from public, anon, authenticated, service_role;
grant select, insert, delete on public.business_receipt_documents to service_role;

-- Only the original source of a linked parent can be shared by its family.
create function argus_private.business_receipt_document_siblings(
    business uuid, upload uuid, one uuid, other uuid
) returns boolean language sql stable security invoker set search_path = '' as $$
    with family as (
        select coalesce((
            select parent_draft_id from public.business_receipt_documents
            where space_id=business and child_draft_id=one
        ), one) as parent_id,
        coalesce((
            select parent_draft_id from public.business_receipt_documents
            where space_id=business and child_draft_id=other
        ), other) as other_id
    )
    select one <> other and exists (
        select 1 from family f
        join public.business_draft_sources l on l.draft_id=f.parent_id and l.space_id=business
        join public.business_sources s on s.id=l.source_id and s.space_id=l.space_id
        where f.parent_id=f.other_id and not l.receipt_part and s.connection_id=upload
            and s.source_key='attachment:'||upload::text
    )
$$;
revoke all on function argus_private.business_receipt_document_siblings(uuid,uuid,uuid,uuid)
    from public, anon, authenticated, service_role;
grant execute on function argus_private.business_receipt_document_siblings(uuid,uuid,uuid,uuid)
    to service_role;

create table public.business_receipt_document_read_states (
    space_id uuid not null references public.spaces(id) on delete cascade,
    person_id uuid not null references auth.users(id) on delete cascade,
    draft_id uuid not null,
    completion_cursor text not null check (length(completion_cursor) = 64),
    seen_at timestamptz not null default clock_timestamp(),
    primary key (space_id, person_id, draft_id),
    foreign key (draft_id, space_id)
        references public.financial_import_events(id, owner_space_id) on delete cascade
);

create index business_receipt_document_read_states_draft_idx
    on public.business_receipt_document_read_states(draft_id, space_id);
create index business_receipt_document_read_states_person_idx
    on public.business_receipt_document_read_states(person_id);

alter table public.business_receipt_document_read_states enable row level security;
revoke all on public.business_receipt_document_read_states from public, anon, authenticated, service_role;
grant select, insert, update, delete on public.business_receipt_document_read_states to service_role;

-- Extend the existing human command constraint without owning its other names.
do $migration$
declare
    prior text;
begin
    select pg_get_constraintdef(oid) into strict prior
    from pg_constraint
    where conrelid = 'public.business_action_receipts'::regclass
      and conname = 'business_action_receipts_unplanned_command';
    alter table public.business_action_receipts
        drop constraint business_action_receipts_unplanned_command;
    execute format(
        'alter table public.business_action_receipts '
        'add constraint business_action_receipts_unplanned_command check (%s or '
        '(command->>''action'' = ''create_receipt_documents'') is true)',
        substr(prior, 8, length(prior) - 8)
    );
end
$migration$;
alter table public.business_action_receipts
    add constraint business_receipt_documents_person_command check (
        command->>'action' <> 'create_receipt_documents'
        or ((actor->>'actor_kind' = 'member' and turn_key is null and action_index is null) is true)
    );

alter table public.business_draft_revisions
    drop constraint business_draft_revisions_part_change_check,
    add constraint business_draft_revisions_part_change_check check (part_change is null or (
        jsonb_typeof(part_change) = 'object' and part_change ? 'action'
        and part_change->>'action' in ('added', 'joined', 'separated', 'document_created')
    ));

-- Search keeps the original upload's row and indexes each child by its draft.
-- The prior projection still owns all non-child search entries.
do $migration$
declare
    previous_view text := rtrim(pg_get_viewdef('argus_private.business_search_projection'::regclass), '; ');
begin
    execute format($view$
        create or replace view argus_private.business_search_projection with (security_invoker=true) as
        with previous as not materialized (%s)
        select r.space_id, r.kind, r.record_id, coalesce(f.parent_draft_id,r.draft_id) as draft_id,
            case when r.kind in ('expenses','ventas') and child.child_draft_id is not null
                then null::uuid else r.receipt_id end as receipt_id,
            r.expense_id, r.amount, r.amount_minor, r.currency, r.occurred_on, r.rnc, r.ncf, r.ecf,
            r.fiscal_digits, r.folded, r.note, r.note_folded, r.sender, r.received_at
        from previous r
        left join public.business_receipt_documents child
            on child.space_id=r.space_id and child.child_draft_id=r.draft_id
        left join lateral (
            select l.draft_id as parent_draft_id
            from public.business_draft_sources l
            join public.business_sources s on s.space_id=l.space_id and s.id=l.source_id
            where r.kind='documents' and l.space_id=r.space_id and s.connection_id=r.record_id
                and exists (
                    select 1 from public.business_receipt_documents p
                    where p.parent_draft_id=l.draft_id and p.space_id=l.space_id
                )
            limit 1
        ) f on true
        union all
        select r.space_id, r.kind, e.id, e.id, r.receipt_id, e.activity_id,
            case when pg_input_is_valid(x.amount,'numeric') then x.amount::numeric end,
            null::bigint, x.currency,
            case when pg_input_is_valid(x.issued,'date') then x.issued::date end,
            x.rnc, x.ncf, x.ecf,
            array_remove(array[
                argus_private.business_search_digits(x.rnc),
                argus_private.business_search_digits(x.ncf),
                argus_private.business_search_digits(x.ecf)
            ],null),
            argus_private.business_search_fold(concat_ws(' ',x.merchant,r.folded,x.amount)),
            x.note, argus_private.business_search_fold(x.note), r.sender, r.received_at
        from public.business_receipt_documents f
        join public.financial_import_events e on e.id=f.child_draft_id and e.owner_space_id=f.space_id
        join public.business_draft_sources l on l.draft_id=f.parent_draft_id and l.space_id=f.space_id
        join public.business_sources s on s.id=l.source_id and s.space_id=l.space_id
            and s.source_key='attachment:'||s.connection_id::text
        join previous r on r.kind='documents' and r.record_id=s.connection_id and r.space_id=f.space_id
        left join lateral (
            select
                argus_private.business_search_known(e.resolution->'business'->'facts'->'counterparty') as merchant,
                argus_private.business_search_known(e.resolution->'business'->'facts'->'amount') as amount,
                argus_private.business_search_known(e.resolution->'business'->'facts'->'currency') as currency,
                argus_private.business_search_known(e.resolution->'business'->'facts'->'occurred_on') as issued,
                argus_private.business_search_known(e.resolution->'business'->'facts'->'fiscal'->'rnc') as rnc,
                argus_private.business_search_known(e.resolution->'business'->'facts'->'fiscal'->'ncf') as ncf,
                argus_private.business_search_known(e.resolution->'business'->'facts'->'fiscal'->'ecf') as ecf,
                nullif(e.resolution->>'current_note','') as note
        ) x on true
    $view$, previous_view);
end
$migration$;

create or replace function argus_private.business_search_refresh_draft(p_draft uuid, p_activity uuid)
returns void language plpgsql security definer set search_path = '' as $$
begin
    perform argus_private.business_search_refresh('documents', s.connection_id)
    from public.business_draft_sources l
    join public.business_sources s on s.id=l.source_id and s.space_id=l.space_id
    where l.draft_id=p_draft and s.connection_id is not null;
    if exists (select 1 from public.business_receipt_documents where child_draft_id=p_draft) then
        perform argus_private.business_search_refresh('documents', p_draft);
    end if;
    if p_activity is not null then
        perform argus_private.business_search_refresh_activity(p_activity);
    end if;
end
$$;

create function argus_private.business_search_on_document_link() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
    if tg_op = 'UPDATE' then
        if old.parent_draft_id is distinct from new.parent_draft_id then
            perform argus_private.business_search_refresh_draft(old.parent_draft_id, null);
        end if;
        if old.child_draft_id is distinct from new.child_draft_id then
            perform argus_private.business_search_refresh('documents', old.child_draft_id);
        end if;
    end if;
    perform argus_private.business_search_refresh_draft(
        coalesce(new.parent_draft_id, old.parent_draft_id), null
    );
    perform argus_private.business_search_refresh(
        'documents', coalesce(new.child_draft_id, old.child_draft_id)
    );
    return null;
end
$$;
revoke all on function argus_private.business_search_on_document_link()
    from public, anon, authenticated;
create trigger business_search_document_link
after insert or update or delete on public.business_receipt_documents
for each row execute function argus_private.business_search_on_document_link();

commit;
