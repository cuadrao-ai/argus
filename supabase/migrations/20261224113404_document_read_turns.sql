begin;
set local lock_timeout = '5s';

alter table public.financial_document_extractions
    add column read_person_id uuid references auth.users(id) on delete set null;

create index financial_document_extractions_read_person_idx
    on public.financial_document_extractions (read_person_id)
    where read_person_id is not null;

create index financial_document_extractions_read_head_idx
    on public.financial_document_extractions
    (coalesce(read_person_id,user_id), created_at, connection_id)
    where draft->>'status'='queued'
      and (draft->>'source_available')::boolean
      and preparation_job->>'dispatched_at' is null
      and (preparation_job->>'draft_version')::integer=(draft->>'version')::integer;

create index financial_document_extractions_dispatched_idx
    on public.financial_document_extractions (connection_id)
    where draft->>'status'='queued' and preparation_job->>'dispatched_at' is not null;

create index financial_source_connections_read_lease_idx
    on public.financial_source_connections (lease_until)
    where source='statement' and status<>'disconnected' and lease_until is not null;

create table argus_private.document_read_turns (
    person_id uuid primary key references auth.users(id) on delete cascade,
    last_granted_at timestamptz not null
);
alter table argus_private.document_read_turns enable row level security;
revoke all on argus_private.document_read_turns from public, anon, authenticated;
create index document_read_turns_latest_idx
    on argus_private.document_read_turns (last_granted_at desc);

commit;
