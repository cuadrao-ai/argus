create table public.dominican_locations (
    code text primary key,
    parent_code text references public.dominican_locations (code),
    name text not null check (length(btrim(name)) > 0),
    source_version text not null check (source_version ~ '^[0-9]{4}-(0[1-9]|1[0-2])$'),
    check (
        (parent_code is null and code ~ '^DO-(0[1-9]|[12][0-9]|3[0-2])$')
        or (
            parent_code is not null
            and parent_code ~ '^DO-(0[1-9]|[12][0-9]|3[0-2])$'
            and code ~ '^[0-9]{2}(0[1-9]|[1-9][0-9])$'
            and code like substring(parent_code from 4) || '%'
        )
    )
);

alter table public.dominican_locations enable row level security;
revoke all on public.dominican_locations from public, anon, authenticated;
grant select on public.dominican_locations to authenticated;
grant select on public.dominican_locations to service_role;
create policy dominican_locations_read on public.dominican_locations
    for select to authenticated using (true);
