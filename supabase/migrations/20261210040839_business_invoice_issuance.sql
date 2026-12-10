-- Service-only invoice workspace defaults, durable send permits and private originals.
-- These are not the historic, manifest-bound sandbox proof rows.
create table public.business_invoice_setup (
    space_id uuid primary key references public.spaces(id) on delete cascade,
    branch text not null default '' check (length(branch) <= 20),
    income_type smallint not null default 1 check (income_type between 1 and 6),
    payment_type text not null default 'cash' check (payment_type in ('cash','credit')),
    certificate_rnc text check (certificate_rnc ~ '^[0-9]{9}$'),
    company_id text unique check (company_id ~ '^[A-Za-z0-9_-]{1,120}$'),
    certificate_expires_on date,
    certificate_claim uuid,
    check ((company_id is null) = (certificate_rnc is null)),
    check ((company_id is null) = (certificate_expires_on is null))
);

-- The unique invoice and e-NCF row is the committed, single-contact permit.
-- An allocation cannot be returned on rejection or timeout.
alter table public.business_invoice_revisions
    add constraint business_invoice_revisions_issue_scope
    unique (space_id,invoice_id,id);

create table public.business_invoice_issues (
    id uuid primary key default gen_random_uuid(),
    space_id uuid not null references public.spaces(id) on delete cascade,
    invoice_id uuid unique not null references public.business_invoices(id) on delete cascade,
    revision_id uuid not null,
    company_id text not null check (company_id ~ '^[A-Za-z0-9_-]{1,120}$'),
    issuer text not null check (issuer ~ '^[0-9]{9}$'),
    kind text not null check (kind in ('E31','E32')),
    number text not null check (number ~ '^E3[12][0-9]{10}$' and left(number,3)=kind),
    review_digest text not null check (review_digest ~ '^[0-9a-f]{64}$'),
    payload jsonb not null check (octet_length(payload::text) <= 65536),
    representation jsonb not null check (octet_length(representation::text) <= 131072),
    actor jsonb not null,
    state text not null default 'sending'
        check (state in ('sending','waiting','unknown','accepted','accepted_conditional','rejected')),
    created_at timestamptz not null default clock_timestamp(),
    ever_unknown boolean not null default false,
    diagnostic text check (length(diagnostic) <= 80),
    provider_document_id text check (provider_document_id ~ '^[A-Za-z0-9_-]{1,120}$'),
    unique (space_id,id),
    unique (issuer, number),
    unique (company_id, provider_document_id),
    foreign key (space_id, invoice_id, revision_id)
        references public.business_invoice_revisions(space_id,invoice_id,id) on delete cascade,
    foreign key (space_id, invoice_id)
        references public.business_invoices(space_id,id) on delete cascade
);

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
    from public, anon, authenticated;
grant select, insert, update on public.business_invoice_setup,
    public.business_invoice_issues to service_role;
grant select, insert on public.business_invoice_issue_observations,
    public.business_invoice_archive to service_role;

alter table public.business_action_receipts
    drop constraint business_action_receipts_unplanned_command,
    add constraint business_action_receipts_unplanned_command check (
        turn_key is not null or ((command->>'action') = any (array[
            'review_draft'::text,
            'approve_expense'::text,
            'capture_note'::text,
            'approve_income'::text,
            'prepare_attachment'::text,
            'owner_grant'::text,
            'grant_access'::text,
            'invite_access'::text,
            'accept_invite'::text,
            'revoke_grant'::text,
            'revoke_invite'::text,
            'rebind_attachment'::text,
            'settle_remainder'::text,
            'access_seen'::text,
            'email_ai_consent_declined'::text,
            'mark_personal'::text,
            'decide_606'::text,
            'receipt_upload'::text,
            'receipt_review'::text,
            'receipt_confirm'::text,
            'approve_refund'::text,
            'set_business_rnc'::text,
            'resolve_duplicate'::text,
            'change_role'::text,
            'edit_current_note'::text,
            'append_supporting_file'::text,
            'unlink_supporting_file'::text,
            'restore_supporting_file'::text,
            'reopen_draft'::text,
            'set_business_legal_name'::text,
            'delete_document'::text,
            'restore_document'::text,
            'purge_document'::text,
            'invoice_setup_saved'::text,
            'invoice_certificate_saved'::text,
            'invoice_range_added'::text,
            'invoice_sent'::text,
            'invoice_accepted'::text
        ])) is true
    );
