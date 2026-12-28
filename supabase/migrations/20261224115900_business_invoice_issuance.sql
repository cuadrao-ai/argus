-- Certificate binding, one row per attempt to send an invoice, what the fiscal
-- service reported about it, and the private originals.

begin;

set local lock_timeout = '5s';

create table public.business_invoice_setup (
    space_id uuid primary key references public.spaces(id) on delete cascade,
    branch text not null default '' check (length(branch) <= 20),
    certificate_rnc text check (certificate_rnc ~ '^[0-9]{9}$'),
    company_id text unique check (company_id ~ '^[A-Za-z0-9_-]{1,120}$'),
    certificate_expires_on date,
    certificate_claim uuid,
    certificate_busy_until timestamptz,
    -- The tax ID of a company create that went out and has no clear answer.
    certificate_create_rnc text check (certificate_create_rnc ~ '^[0-9]{9}$'),
    check (certificate_busy_until is null or certificate_claim is not null),
    check ((company_id is null) = (certificate_rnc is null)),
    check ((company_id is null) = (certificate_expires_on is null))
);

alter table public.business_invoice_revisions
    add constraint business_invoice_revisions_issue_scope unique (space_id,invoice_id,id);

create table public.business_invoice_issues (
    id uuid primary key default gen_random_uuid(),
    space_id uuid not null references public.spaces(id) on delete cascade,
    invoice_id uuid not null,
    revision_id uuid not null,
    company_id text not null check (company_id ~ '^[A-Za-z0-9_-]{1,120}$'),
    issuer text not null check (issuer ~ '^[0-9]{9}$'),
    kind text not null check (kind in ('E31','E32')),
    number text not null check (number ~ '^E3[12][0-9]{10}$' and left(number,3)=kind),
    review_digest text not null check (review_digest ~ '^[0-9a-f]{64}$'),
    payload jsonb not null check (octet_length(payload::text) <= 65536),
    representation jsonb not null check (octet_length(representation::text) <= 131072),
    actor jsonb not null,
    state text not null default 'sending' check (state in
        ('sending','waiting','unknown','accepted','accepted_conditional','rejected','not_sent')),
    created_at timestamptz not null default clock_timestamp(),
    ever_unknown boolean not null default false,
    sequence_consumed boolean,
    diagnostic text check (length(diagnostic) <= 80),
    provider_document_id text check (provider_document_id ~ '^[A-Za-z0-9_-]{1,120}$'),
    -- A send whose result was ever unknown is never closed as rejected or not sent.
    check (not (ever_unknown and state in ('rejected','not_sent'))),
    check (state <> 'not_sent' or provider_document_id is null),
    unique (space_id,id),
    unique (company_id, provider_document_id),
    foreign key (space_id, invoice_id, revision_id)
        references public.business_invoice_revisions(space_id,invoice_id,id) on delete cascade,
    foreign key (space_id, invoice_id)
        references public.business_invoices(space_id,id) on delete cascade
);
-- An invoice has one live attempt. A number belongs to one attempt until that
-- attempt closes as not sent with the number confirmed as not used.
create unique index business_invoice_issues_one_live_attempt
    on public.business_invoice_issues (invoice_id)
    where state not in ('rejected','not_sent');
create unique index business_invoice_issues_one_number_holder
    on public.business_invoice_issues (issuer, number)
    where not (state='not_sent' and sequence_consumed is false);
create index business_invoice_issues_by_invoice
    on public.business_invoice_issues (space_id, invoice_id, created_at desc);
-- A callback names a number, and not always its issuer.
create index business_invoice_issues_by_number
    on public.business_invoice_issues (number);
create index business_invoice_issues_by_actor
    on public.business_invoice_issues ((actor->>'actor_id'));
create index business_invoice_issues_by_issuer_person
    on public.business_invoice_issues ((actor->>'issuer_id'));

create table public.business_invoice_issue_observations (
    space_id uuid not null,
    issue_id uuid not null,
    digest text not null check (digest ~ '^[0-9a-f]{64}$'),
    evidence jsonb not null check (octet_length(evidence::text) <= 4096),
    observed_at timestamptz not null default clock_timestamp(),
    primary key (issue_id,digest),
    foreign key (space_id,issue_id)
        references public.business_invoice_issues(space_id,id) on delete cascade
);

create table public.business_invoice_archive (
    space_id uuid not null,
    issue_id uuid primary key,
    pdf bytea not null check (octet_length(pdf) between 1 and 8388608),
    xml bytea not null check (octet_length(xml) between 1 and 8388608),
    pdf_sha256 text not null check (pdf_sha256 ~ '^[0-9a-f]{64}$'),
    xml_sha256 text not null check (xml_sha256 ~ '^[0-9a-f]{64}$'),
    foreign key (space_id,issue_id)
        references public.business_invoice_issues(space_id,id) on delete cascade
);

alter table public.business_invoice_setup enable row level security;
alter table public.business_invoice_issues enable row level security;
alter table public.business_invoice_issue_observations enable row level security;
alter table public.business_invoice_archive enable row level security;
revoke all on public.business_invoice_setup, public.business_invoice_issues,
    public.business_invoice_issue_observations, public.business_invoice_archive
    from public, anon, authenticated, service_role;
grant select, insert, update on public.business_invoice_setup,
    public.business_invoice_issues to service_role;
grant select, insert on public.business_invoice_issue_observations,
    public.business_invoice_archive to service_role;

-- What was sent never changes. An outcome only moves forward, and the printed
-- copy gains its verification data once.
create function argus_private.business_invoice_issue_guard() returns trigger
    language plpgsql security definer
    set search_path to ''
    as $$
declare v_outcome constant text[]:=array['state','ever_unknown','sequence_consumed','diagnostic',
    'provider_document_id','representation'];
begin
    if tg_op='UPDATE' and tg_table_name='business_invoice_issues' then
        if argus_private.business_custody_identity_change(tg_table_name,to_jsonb(old),to_jsonb(new)) then
            return new;
        end if;
        if (to_jsonb(new)-v_outcome)=(to_jsonb(old)-v_outcome)
            and (new.representation=old.representation
                or (old.representation->>'verification' is null
                    and new.representation-'verification'=old.representation-'verification'))
            and (new.state=old.state
                or (new.state<>'sending' and old.state in ('sending','waiting','unknown')))
            and new.ever_unknown>=old.ever_unknown
            and (old.sequence_consumed is not true or new.sequence_consumed is true)
            and (old.provider_document_id is null
                or new.provider_document_id is not distinct from old.provider_document_id) then
            return new;
        end if;
    end if;
    raise exception 'invoice_issue_immutable' using errcode='23514';
end;
$$;
revoke all on function argus_private.business_invoice_issue_guard() from public;
create trigger business_invoice_issue_guard before update on public.business_invoice_issues
    for each row execute function argus_private.business_invoice_issue_guard();
create trigger business_invoice_observation_guard before update on public.business_invoice_issue_observations
    for each row execute function argus_private.business_invoice_issue_guard();
create trigger business_invoice_archive_guard before update on public.business_invoice_archive
    for each row execute function argus_private.business_invoice_issue_guard();

-- An invoice with a live attempt cannot get a new version.
create or replace function argus_private.business_invoice_immutable() returns trigger
    language plpgsql
    set search_path to ''
    as $$
begin
    if tg_table_name in ('business_invoice_revisions','business_invoice_commands') then
        raise exception 'invoice_revision_immutable' using errcode='23514';
    end if;
    if new is distinct from old and (old.operation_id is not null
        or exists(select 1 from public.business_invoice_issues i
            where i.invoice_id=old.id and i.state not in ('rejected','not_sent'))) then
        raise exception 'invoice_issue_immutable' using errcode='23514';
    end if;
    return new;
end;
$$;

-- A departure and a custody move rewrite who sent an invoice, under the same
-- saved proof as the other fiscal rows, and an account still named here is kept.
create or replace function argus_private.business_custody_identity_change(p_table text, p_old jsonb, p_new jsonb) returns boolean
    language plpgsql
    set search_path to ''
    set enable_seqscan to off
    as $$
declare m record; expected jsonb; actor uuid;
begin
    if p_table<>all(array['business_fiscal_operations','business_fiscal_observations','business_invoice_issues']) then
        return argus_private.business_custody_before_fiscal_identity_change(p_table,p_old,p_new);
    end if;
    if current_user<>'postgres' then return false; end if;
    if coalesce(current_setting('argus.business_custody_space',true),'')<>'' then
        -- Existing custody validation is generic for typed JSON identities.
        return argus_private.business_custody_graph_identity_change(p_table,p_old,p_new);
    end if;
    if coalesce(current_setting('argus.business_departure_actor',true),'')='' then return false; end if;
    actor:=current_setting('argus.business_departure_actor')::uuid;
    select a.* into m from argus_private.business_departure_aliases a
        join argus_private.account_deletion_runs d on d.id=a.deletion_run_id
        where a.actor_id=actor and a.departing_user_id=d.user_id and a.claim_id=d.claim_id
        and d.claimed_until>clock_timestamp() and d.status<>'done';
    if not found or p_old->>'space_id' is distinct from m.space_id::text then return false; end if;
    expected:=argus_private.business_custody_identity_json(p_old,m.departing_user_id::text,m.departing_user_id::text,m.actor_id::text);
    return expected=p_new and exists(select 1 from argus_private.business_custody_changes
        where space_id=m.space_id and table_name=p_table and old_row=p_old and new_row=p_new);
end;
$$;

create or replace function argus_private.business_fiscal_actor_retained() returns trigger
    language plpgsql security definer
    set search_path to ''
    as $$
begin
    if exists(select 1 from public.business_fiscal_operations o where
        o.prepared_actor->>'actor_id'=old.id::text or o.prepared_actor->>'issuer_id'=old.id::text
        or o.approved_actor->>'actor_id'=old.id::text or o.approved_actor->>'issuer_id'=old.id::text)
        or exists(select 1 from public.business_invoice_issues i where
            i.actor->>'actor_id'=old.id::text or i.actor->>'issuer_id'=old.id::text) then
        raise exception 'business_custody_identity_detachment_required' using errcode='23514';
    end if;
    return old;
end;
$$;

-- The ledger also accepts what a person does about invoicing.
do $migration$
declare v_allowed text;
begin
    select pg_get_expr(conbin,conrelid) into strict v_allowed from pg_constraint
        where conrelid='public.business_action_receipts'::regclass
            and conname='business_action_receipts_unplanned_command';
    execute format(
        'alter table public.business_action_receipts '
        'drop constraint business_action_receipts_unplanned_command, '
        'add constraint business_action_receipts_unplanned_command check (%s or '
        '((command->>''action'') = any (array[''invoice_setup_saved'',''invoice_certificate_saved'','
        '''invoice_range_added'',''invoice_sent'',''invoice_accepted''])) is true)',
        v_allowed
    );
end
$migration$;
alter table public.business_action_receipts
    add constraint business_invoice_human_commands check (
        command->>'action' <> all (array['invoice_setup_saved','invoice_certificate_saved',
            'invoice_range_added','invoice_sent','invoice_accepted'])
        or (actor->>'actor_kind' = 'member' and turn_key is null and action_index is null) is true
    );

commit;
