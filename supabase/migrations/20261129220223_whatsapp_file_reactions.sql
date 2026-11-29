begin;

set local lock_timeout = '5s';
set local statement_timeout = '60s';

-- A saved file's reaction on the sender's message (#2562). While the reaction
-- can still change, the row keeps the sealed reply sample (sender and message
-- id) and the end of the 24-hour service window. Both are erased once ✅ is
-- shown, the window ends, the sender link ends or the sender is erased.
-- reaction is what WhatsApp accepted. reaction_due_at is the claim one sender
-- holds and the next time the worker looks at the file.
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

-- Account erasure keeps a shared receipt's inbound row but drops its sender.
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
