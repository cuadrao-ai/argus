begin;

set local lock_timeout = '5s';
create extension if not exists btree_gist with schema extensions;

-- The last number reserved for an issuer and document type. It never moves back,
-- even when a Business is purged and its ranges leave. It keeps no account,
-- workspace, readable tax ID or invoice.
create table argus_private.business_invoice_series (
    issuer_key bytea not null check (octet_length(issuer_key) = 32),
    kind text not null check (kind in ('E31', 'E32')),
    last_reserved bigint not null default 0 check (last_reserved between 0 and 9999999999),
    primary key (issuer_key, kind)
);

create table argus_private.business_invoice_ranges (
    id uuid primary key default gen_random_uuid(),
    space_id uuid not null references public.spaces(id) on delete cascade,
    issuer_key bytea not null,
    kind text not null,
    authorization_number text not null check (length(trim(authorization_number)) between 1 and 80),
    first_seq bigint not null check (first_seq >= 1),
    last_seq bigint not null check (last_seq between first_seq and 9999999999),
    expires_on date check (kind <> 'E31' or expires_on is not null),
    foreign key (issuer_key, kind) references argus_private.business_invoice_series,
    exclude using gist (
        issuer_key extensions.gist_bytea_ops with =,
        kind extensions.gist_text_ops with =,
        int8range(first_seq, last_seq, '[]') with &&
    )
);
create index business_invoice_ranges_by_space
    on argus_private.business_invoice_ranges (space_id, issuer_key, kind, first_seq);

alter table argus_private.business_invoice_series enable row level security;
alter table argus_private.business_invoice_ranges enable row level security;
revoke all on argus_private.business_invoice_series, argus_private.business_invoice_ranges
    from public, anon, authenticated;
grant select, insert, update(last_reserved) on argus_private.business_invoice_series to service_role;
grant select, insert on argus_private.business_invoice_ranges to service_role;

commit;
