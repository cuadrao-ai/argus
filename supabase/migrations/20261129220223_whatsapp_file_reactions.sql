begin;

set local lock_timeout = '5s';
set local statement_timeout = '60s';

alter table public.whatsapp_inbound_messages
    add column reaction text check (reaction in ('👀', '✅')),
    add column reaction_envelope bytea,
    add column reaction_window_ends_at timestamptz,
    add column reaction_due_at timestamptz,
    add constraint whatsapp_inbound_reaction_shape check (
        (reaction_envelope is null) = (reaction_window_ends_at is null)
        and (reaction_envelope is null or (status = 'captured' and not capture_duplicate))
        and (reaction_due_at is null or reaction_envelope is not null)
    );

create index whatsapp_inbound_reaction_due_idx
    on public.whatsapp_inbound_messages (reaction_window_ends_at)
    where reaction_envelope is not null;

-- Account erasure keeps a shared receipt's inbound row and drops its sender
-- (erase_whatsapp_receipt_sender); the sealed sender must not outlive it.
create function argus_private.forget_erased_whatsapp_reaction() returns trigger
language plpgsql set search_path='' as $$
begin
    new.reaction_envelope := null;
    new.reaction_window_ends_at := null;
    new.reaction_due_at := null;
    return new;
end;
$$;
revoke all on function argus_private.forget_erased_whatsapp_reaction() from public,anon,authenticated;
create trigger forget_erased_whatsapp_reaction
before update of sender_hash on public.whatsapp_inbound_messages
for each row when (new.sender_hash is null and new.reaction_envelope is not null)
execute function argus_private.forget_erased_whatsapp_reaction();

commit;
