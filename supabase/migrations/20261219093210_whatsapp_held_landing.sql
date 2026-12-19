begin;

set local lock_timeout = '5s';
set local statement_timeout = '60s';

-- An assigned file whose Business record is built. Null means the worker still owes the landing.
alter table public.whatsapp_held_files add column landed_at timestamptz;

-- Every assignment made before this column landed inside its own transaction.
update public.whatsapp_held_files set landed_at = settled_at where state = 'assigned';

alter table public.whatsapp_held_files
  add constraint whatsapp_held_files_landing_check
    check (landed_at is null or state = 'assigned');

create index whatsapp_held_files_landing_idx
  on public.whatsapp_held_files (settled_at, id)
  where state = 'assigned' and landed_at is null;

comment on column public.whatsapp_held_files.landed_at is
  'When the documents worker finished placing an assigned file in its Business. Null on an assigned row is the durable landing marker.';

commit;
