begin;

set local lock_timeout = '5s';
set local statement_timeout = '60s';

-- Copy valid legacy marks before a pending transition can clear their file's time.
alter table public.whatsapp_held_notice_reads add column run_held_at timestamptz;

update public.whatsapp_held_notice_reads r
   set run_held_at = h.held_at
  from public.whatsapp_held_files h
 where (h.user_id, h.id) = (r.user_id, r.run_id);

-- A missing or foreign file already read as no mark in the old server.
delete from public.whatsapp_held_notice_reads where run_held_at is null;

alter table public.whatsapp_held_notice_reads alter column run_held_at set not null;

comment on table public.whatsapp_held_notice_reads is
  'The private bell read mark owns its position (run_held_at, run_id), independently of the held file row.';

alter table public.whatsapp_held_files
  alter column reason drop not null,
  alter column held_at drop not null,
  drop constraint whatsapp_held_files_state_check,
  drop constraint whatsapp_held_files_reason_check,
  drop constraint whatsapp_held_files_check,
  add constraint whatsapp_held_files_state_check
    check (state in ('pending', 'held', 'assigned', 'expired')),
  add constraint whatsapp_held_files_reason_check
    check ((state = 'pending') = (reason is null)
      and (reason is null or reason in ('no_buyer_rnc', 'no_match', 'two_matches',
        'no_eligible_business', 'held_read_cap', 'read_failed')
        or (state = 'assigned' and reason = 'matched'))),
  add constraint whatsapp_held_files_settlement_check
    check ((state in ('pending', 'held')) = (settled_at is null)),
  add constraint whatsapp_held_files_held_at_check
    check ((state <> 'pending' or held_at is null)
      and (state not in ('held', 'expired') or held_at is not null));

create or replace function argus_private.nudge_notices()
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
      when 'whatsapp_held_files' then
        if tg_op = 'INSERT' then
          v_people := array(select distinct user_id from new_rows where state = 'held');
        else
          v_people := array(
            select distinct n.user_id from new_rows n join old_rows o on o.id = n.id
             where n.state is distinct from o.state
               and (n.state = 'held' or o.state = 'held'));
        end if;
      when 'whatsapp_held_notice_reads' then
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

commit;
