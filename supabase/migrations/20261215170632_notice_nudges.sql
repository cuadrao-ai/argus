begin;

set local lock_timeout = '5s';
set local statement_timeout = '60s';

-- #2913: when a person's notices change, the database tells that person's
-- private channel to read again. The message carries no notice data.

-- The one place that says a person's notices changed. Each statement sends
-- each person one message, and a failed send never fails the write.
create function argus_private.nudge_notices()
returns trigger
language plpgsql security definer
set search_path = ''
as $$
declare
  v_invites uuid[];
  v_people uuid[];
  v_person uuid;
begin
  -- A database without the push service has nothing to send to.
  if to_regprocedure('realtime.send(jsonb,text,text,boolean)') is null then
    return null;
  end if;
  begin
    case tg_table_name
      when 'whatsapp_held_files', 'whatsapp_held_notice_reads' then
        v_people := array(select distinct user_id from new_rows);
      when 'business_notifications' then
        v_people := array(select distinct recipient_user_id from new_rows);
      when 'business_access_invites' then
        if tg_op = 'INSERT' then
          v_invites := array(select id from new_rows);
        else
          -- Sent, withdrawn or accepted. A delivery state is not a notice fact.
          v_invites := array(
            select n.id from new_rows n join old_rows o on o.id = n.id
             where (n.revoked_at, n.accepted_at)
                   is distinct from (o.revoked_at, o.accepted_at));
        end if;
      when 'spaces' then
        -- A Business that closes or reopens changes its unanswered invitations.
        v_invites := array(
          select i.id from new_rows n join old_rows o on o.id = n.id
            join public.business_access_invites i on i.space_id = n.id
           where n.closed_at is distinct from o.closed_at
             and i.accepted_at is null and i.revoked_at is null);
      when 'business_client_grants' then
        -- An issuer who loses the right changes the invitations they sent.
        v_invites := array(
          select i.id from new_rows n join old_rows o on o.id = n.id
            join public.business_access_invites i
              on i.space_id = n.space_id and i.issuer_id = n.grantee_id
           where (n.revoked_at, n.business_role, n.expires_at)
                 is distinct from (o.revoked_at, o.business_role, o.expires_at)
             and i.accepted_at is null and i.revoked_at is null);
    end case;
    if v_invites is not null then
      -- An invitation is addressed to its recipient, else to the account
      -- that holds its email.
      v_people := array(
        select distinct coalesce(i.recipient_id, u.id)
          from public.business_access_invites i
          left join auth.users u
            on i.recipient_id is null and lower(u.email) = i.email
         where i.id = any(v_invites)
           and coalesce(i.recipient_id, u.id) is not null);
    end if;
    foreach v_person in array v_people loop
      perform realtime.send(
        '{}'::jsonb, 'changed', 'notices:' || v_person::text, true);
    end loop;
  exception when others then
    raise warning 'notice_nudge_not_sent: %', sqlerrm;
  end;
  return null;
end;
$$;

revoke all on function argus_private.nudge_notices() from public, anon, authenticated;

comment on function argus_private.nudge_notices() is
  'Sends one empty message on notices:<user id> for each person whose notices a statement changed. A failed send never fails the write.';

create trigger notices_nudge_insert after insert on public.whatsapp_held_files
  referencing new table as new_rows
  for each statement execute function argus_private.nudge_notices();
create trigger notices_nudge_update after update on public.whatsapp_held_files
  referencing old table as old_rows new table as new_rows
  for each statement execute function argus_private.nudge_notices();

create trigger notices_nudge_insert after insert on public.whatsapp_held_notice_reads
  referencing new table as new_rows
  for each statement execute function argus_private.nudge_notices();
create trigger notices_nudge_update after update on public.whatsapp_held_notice_reads
  referencing old table as old_rows new table as new_rows
  for each statement execute function argus_private.nudge_notices();

create trigger notices_nudge_insert after insert on public.business_notifications
  referencing new table as new_rows
  for each statement execute function argus_private.nudge_notices();
create trigger notices_nudge_update after update on public.business_notifications
  referencing old table as old_rows new table as new_rows
  for each statement execute function argus_private.nudge_notices();

create trigger notices_nudge_insert after insert on public.business_access_invites
  referencing new table as new_rows
  for each statement execute function argus_private.nudge_notices();
create trigger notices_nudge_update after update on public.business_access_invites
  referencing old table as old_rows new table as new_rows
  for each statement execute function argus_private.nudge_notices();

create trigger notices_nudge_update after update on public.spaces
  referencing old table as old_rows new table as new_rows
  for each statement execute function argus_private.nudge_notices();

create trigger notices_nudge_update after update on public.business_client_grants
  referencing old table as old_rows new table as new_rows
  for each statement execute function argus_private.nudge_notices();

-- Who may listen: a signed-in person, to their own topic only. No insert
-- policy exists, so no client can send.
do $migration$
begin
  if to_regclass('realtime.messages') is null then
    raise notice 'realtime.messages is absent: no listening rule to create';
    return;
  end if;
  execute $policy$
    create policy notices_own_topic on realtime.messages
      for select to authenticated
      using (extension = 'broadcast'
             and topic = 'notices:' || (select auth.uid())::text)
  $policy$;
end;
$migration$;

commit;
