begin;

create table public.whatsapp_held_notice_reads (
    user_id uuid primary key references auth.users(id) on delete cascade,
    run_id uuid not null
);

alter table public.whatsapp_held_notice_reads enable row level security;
revoke all on public.whatsapp_held_notice_reads from public, anon, authenticated;
grant all on public.whatsapp_held_notice_reads to service_role;
create policy whatsapp_held_notice_reads_own on public.whatsapp_held_notice_reads
    for select to authenticated using (user_id=auth.uid());

comment on table public.whatsapp_held_notice_reads is 'The bell notice for WhatsApp files waiting in Archivos sin negocio: the waiting run this person has read, named by its first held file. A later run is unread. Server-only.';
commit;
