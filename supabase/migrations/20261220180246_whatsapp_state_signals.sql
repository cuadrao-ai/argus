begin;

set local lock_timeout = '5s';
set local statement_timeout = '60s';

alter table public.whatsapp_inbound_messages
    drop constraint whatsapp_inbound_messages_reaction_check,
    drop constraint whatsapp_inbound_reaction_shape,
    drop constraint whatsapp_inbound_download_envelope_shape,
    add column reaction_lease_until timestamptz,
    add constraint whatsapp_inbound_messages_reaction_check
        check (reaction in ('👀', '📌', '✅')),
    add constraint whatsapp_inbound_reaction_shape check (
        (reaction_envelope is null) = (reaction_window_ends_at is null)
        and (reaction_envelope is null or status = 'captured')
        and (
            (reaction_due_at is null and reaction_lease_until is null)
            or reaction_envelope is not null
        )
    ),
    add constraint whatsapp_inbound_download_envelope_shape check (
        (download_envelope is null) = (download_due_at is null)
        and (
            download_envelope is null
            or (
                destination_owner_id is not null
                and (
                    status in ('received', 'failed')
                    or (status = 'rejected' and error_code is not distinct from 'whatsapp_media_unsupported')
                )
                and case when octet_length(download_envelope) > 29
                    then get_byte(download_envelope, 0) = 1 else false end
            )
        )
    );

create or replace function argus_private.clear_settled_whatsapp_download() returns trigger
language plpgsql set search_path = '' as $$
begin
    if new.status = 'rejected' and new.error_code = 'whatsapp_media_unsupported'
        and (tg_op = 'INSERT' or old.status = 'rejected' or old.download_envelope is null) then
        return new;
    end if;
    if new.status not in ('received', 'failed')
        or (new.status = 'failed' and new.claim_until is null) then
        new.download_envelope := null;
        new.download_due_at := null;
    end if;
    return new;
end;
$$;
revoke all on function argus_private.clear_settled_whatsapp_download()
    from public, anon, authenticated;

create or replace function argus_private.forget_erased_whatsapp_reaction() returns trigger
language plpgsql set search_path = '' as $$
begin
    new.reaction_envelope := null;
    new.reaction_window_ends_at := null;
    new.reaction_due_at := null;
    new.reaction_lease_until := null;
    return new;
end;
$$;
revoke all on function argus_private.forget_erased_whatsapp_reaction()
    from public, anon, authenticated;

create function argus_private.rearm_whatsapp_file_reaction() returns trigger
language plpgsql set search_path = '' as $$
begin
    perform 1 from public.whatsapp_inbound_messages m
    join after_files a on a.provider_message_key = m.provider_message_key
    join before_files b on b.id = a.id
    where a.state is distinct from b.state and m.reaction_envelope is not null
    order by m.provider_message_key for update of m;

    update public.whatsapp_inbound_messages m set reaction_due_at = null
    from before_files b join after_files a on a.id = b.id
    where a.state is distinct from b.state
      and m.provider_message_key = a.provider_message_key
      and m.reaction_envelope is not null
      and m.reaction_due_at is not null
      and m.reaction_lease_until is null;
    if found then
        perform pg_catalog.pg_notify('cuadrao_document_jobs', '');
    end if;
    return null;
end;
$$;
revoke all on function argus_private.rearm_whatsapp_file_reaction()
    from public, anon, authenticated;

create trigger rearm_whatsapp_file_reaction
after update on public.whatsapp_held_files
referencing old table as before_files new table as after_files
for each statement execute function argus_private.rearm_whatsapp_file_reaction();

commit;
