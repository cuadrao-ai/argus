begin;

set local lock_timeout = '5s';
set local statement_timeout = '60s';

alter table public.whatsapp_inbound_messages
    add column download_envelope bytea,
    add column download_due_at timestamptz,
    add column download_attempts smallint not null default 0
        check (download_attempts between 0 and 100),
    add constraint whatsapp_inbound_download_envelope_shape check (
        (download_envelope is null) = (download_due_at is null)
        and (
            download_envelope is null
            or (
                destination_owner_id is not null
                and status in ('received', 'failed')
                and case when octet_length(download_envelope) > 29
                    then get_byte(download_envelope, 0) = 1 else false end
            )
        )
    );

create index whatsapp_inbound_download_due
    on public.whatsapp_inbound_messages (download_due_at, provider_message_key)
    where download_envelope is not null;

-- Older writers settle without naming the download columns.
create function argus_private.clear_settled_whatsapp_download() returns trigger
language plpgsql set search_path = '' as $$
begin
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

create trigger clear_settled_whatsapp_download
    before insert or update on public.whatsapp_inbound_messages
    for each row execute function argus_private.clear_settled_whatsapp_download();

create or replace function argus_private.erase_whatsapp_receipt_sender() returns trigger
language plpgsql security definer set search_path='' as $$
declare
    retained_link uuid;
begin
    -- Lock owed rows before the sender links, in the same order as settlement.
    delete from public.whatsapp_inbound_messages
    where destination_owner_id=old.id and download_envelope is not null;
    perform 1 from public.whatsapp_sender_links where destination_owner_id=old.id for update;
    for retained_link in
        update public.whatsapp_sender_links l
        set destination_owner_id=null, wa_id_hash=null, status='revoked',
            linked_at=null, revoked_at=coalesce(revoked_at,clock_timestamp()), reply_language=null
        where l.destination_owner_id=old.id and exists (
            select 1 from public.whatsapp_inbound_messages m
            where m.sender_link_id=l.id and m.connection_id is not null and m.status='captured'
        ) returning l.id
    loop
        update public.whatsapp_inbound_messages
        set destination_owner_id=null, sender_hash=null
        where sender_link_id=retained_link and connection_id is not null and status='captured';
        delete from public.business_whatsapp_ai_consents where sender_link_id=retained_link;
        delete from public.whatsapp_sender_links l where l.id=retained_link
            and not exists(select 1 from public.whatsapp_inbound_messages m
                           where m.sender_link_id=l.id and m.connection_id is not null);
    end loop;
    return old;
end;
$$;

commit;
