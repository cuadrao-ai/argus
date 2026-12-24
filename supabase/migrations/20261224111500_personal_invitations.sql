begin;

alter table argus_private.business_invite_sends
    add column personal_command_key uuid,
    add constraint personal_mail_command_scope check (
        personal_command_key is null or invite_id is null
    );
create unique index personal_mail_command_once
    on argus_private.business_invite_sends(personal_command_key)
    where personal_command_key is not null;

create table argus_private.personal_invitations (
    id uuid primary key default gen_random_uuid(),
    sender_id uuid not null references auth.users(id) on delete cascade,
    recipient_email text,
    delivery_state text check (delivery_state in ('sending', 'failed', 'uncertain', 'accepted')),
    reservation_id uuid references argus_private.business_invite_sends(id),
    created_at timestamptz not null default clock_timestamp(),
    unique nulls not distinct (sender_id, recipient_email),
    check (
        (recipient_email is null and delivery_state is null and reservation_id is null)
        or (recipient_email is not null and recipient_email <> ''
            and recipient_email=lower(btrim(recipient_email))
            and delivery_state is not null and reservation_id is not null)
    )
);
create index personal_invitation_recipient on argus_private.personal_invitations(recipient_email)
    where recipient_email is not null;
create index personal_invitation_reservation on argus_private.personal_invitations(reservation_id)
    where reservation_id is not null;
alter table argus_private.personal_invitations enable row level security;
revoke all on argus_private.personal_invitations from public, anon, authenticated, service_role;

alter table argus_private.access_request_mail
    add column invitation_id uuid references argus_private.personal_invitations(id) on delete set null,
    add column recipient_user_id uuid references auth.users(id) on delete cascade;
create index access_request_invitation on argus_private.access_request_mail(invitation_id)
    where invitation_id is not null;
create index access_request_recipient on argus_private.access_request_mail(recipient_user_id)
    where recipient_user_id is not null;

-- Bind the original address only once, never on a subsequent login or email change.
create function argus_private.bind_personal_invitation_request()
returns trigger language plpgsql security definer set search_path = ''
as $$
begin
    update argus_private.access_request_mail set recipient_user_id=new.id
    where recipient_email=lower(btrim(new.email)) and recipient_user_id is null;
    return new;
end;
$$;
revoke all on function argus_private.bind_personal_invitation_request()
    from public, anon, authenticated, service_role;
create trigger bind_personal_invitation_request after insert on auth.users for each row
when (new.email is not null
    and not coalesce(new.is_anonymous,false)
    and coalesce(new.raw_app_meta_data->>'placeholder','') <> 'true'
    and lower(new.email) not like '%@cuadrao.invalid')
execute function argus_private.bind_personal_invitation_request();

-- The original operation remains writable by the API that predates invitations.
create function public.request_private_alpha_access(
    p_email text, p_language text, p_notice boolean, p_invitation_code uuid
)
returns uuid
language plpgsql security definer set search_path = ''
as $$
declare
    v_email text;
    v_id uuid;
    v_credit uuid;
    v_recipient uuid;
    v_new boolean;
begin
    if p_notice then
        select id into v_recipient from auth.users
        where lower(email)=lower(btrim(p_email)) and not coalesce(is_anonymous,false)
        order by id limit 1 for key share;
        if p_invitation_code is not null then
            select id into v_credit from argus_private.personal_invitations
            where id=p_invitation_code
            for key share;
        end if;
    end if;
    insert into public.private_alpha_allowlist(email, role, language)
    values (lower(btrim(p_email)), 'requested', p_language)
    on conflict (email) do nothing
    returning email into v_email;
    v_new := found;
    if not p_notice then return null; end if;
    if v_email is null then
        select email into v_email from public.private_alpha_allowlist
        where email = lower(btrim(p_email)) and role = 'requested' and disabled_at is null
        for update;
        if not found then return null; end if;
    end if;
    insert into argus_private.access_request_mail(recipient_email, invitation_id, recipient_user_id)
    values (v_email, case when v_new then v_credit else null end, v_recipient)
    on conflict (recipient_email) do nothing
    returning request_id into v_id;
    if v_id is null then
        select request_id into v_id from argus_private.access_request_mail
        where recipient_email = v_email and notice_outcome is distinct from 'accepted';
    end if;
    return v_id;
end;
$$;
revoke all on function public.request_private_alpha_access(text, text, boolean, uuid)
    from public, anon, authenticated, service_role;
grant execute on function public.request_private_alpha_access(text, text, boolean, uuid) to service_role;

create or replace function public.request_private_alpha_access(p_email text, p_language text, p_notice boolean)
returns uuid language sql security definer set search_path = ''
as $$
    select public.request_private_alpha_access(p_email, p_language, p_notice, null::uuid);
$$;

create or replace function public.reserve_access_request_notice(p_request_id uuid, p_limit integer)
returns jsonb
language plpgsql security definer
set search_path = ''
as $$
declare
    v_email text;
    v_inviter_display_name text;
    v_inviter_email text;
    v_mail argus_private.access_request_mail%rowtype;
    v_now timestamptz;
    v_until timestamptz;
begin
    if coalesce(p_limit, 0) < 1 then return null; end if;
    select a.email into v_email
    from public.private_alpha_allowlist a
    join argus_private.access_request_mail m on m.recipient_email = a.email
    where m.request_id = p_request_id and a.role = 'requested' and a.disabled_at is null
    for update of a;
    if not found then return null; end if;
    select * into v_mail from argus_private.access_request_mail
    where request_id = p_request_id for update;
    if not found then return null; end if;

    v_now := clock_timestamp();
    v_until := argus_private.access_mail_claim_end(
        v_mail.notice_key_at, v_mail.notice_claim_until, v_mail.notice_outcome, v_now
    );
    if v_until is null then return null; end if;

    insert into argus_private.access_request_notice_days(day, reservations)
    values ((v_now at time zone 'UTC')::date, 1)
    on conflict (day) do update
        set reservations = access_request_notice_days.reservations + 1
        where access_request_notice_days.reservations < p_limit;
    if not found then return null; end if;

    if v_mail.notice_key is null or v_mail.notice_outcome = 'failed' then
        v_mail.notice_key := gen_random_uuid();
        v_mail.notice_key_at := v_now;
        v_mail.notice_outcome := null;
    else
        v_mail.notice_outcome := 'uncertain';
    end if;
    update argus_private.access_request_mail set
        notice_key = v_mail.notice_key,
        notice_key_at = v_mail.notice_key_at,
        notice_outcome = v_mail.notice_outcome,
        notice_claim_id = gen_random_uuid(),
        notice_claim_until = v_until
    where request_id = p_request_id
    returning * into v_mail;

    if v_mail.invitation_id is not null then
        select p.display_name, u.email into v_inviter_display_name, v_inviter_email
        from argus_private.personal_invitations i
        join auth.users u on u.id=i.sender_id
        left join public.profiles p on p.id=u.id
        where i.id=v_mail.invitation_id;
    end if;
    return jsonb_build_object('email', v_email,
        'claim_id', v_mail.notice_claim_id, 'send_key', v_mail.notice_key)
        || case when v_inviter_email is null then '{}'::jsonb
            else jsonb_build_object('inviter_display_name', v_inviter_display_name,
                'inviter_email', v_inviter_email) end;
end;
$$;


-- Erase the mailbox from the existing ledger, including the original request address.
create or replace function argus_private.forget_personal_invite_sends(p_user_id uuid, p_email text)
returns void language plpgsql security definer set search_path = ''
as $$
begin
    perform argus_private.lock_personal_invite_sends();
    with addresses as (
        select recipient_email as email from argus_private.access_request_mail
        where recipient_user_id=p_user_id
        union select lower(btrim(p_email))
    )
    update argus_private.business_invite_sends
    set personal_sender_id=case when personal_sender_id=p_user_id then null else personal_sender_id end,
        personal_recipient_email=case when personal_recipient_email in (select email from addresses)
            then null else personal_recipient_email end
    where personal_sender_id=p_user_id or personal_recipient_email in (select email from addresses);
end;
$$;

create function argus_private.forget_personal_invitations(p_user_id uuid, p_email text)
returns void language plpgsql security definer set search_path = ''
as $$
begin
    perform argus_private.forget_personal_invite_sends(p_user_id, p_email);
    delete from argus_private.personal_invitations
    where sender_id=p_user_id or recipient_email=lower(btrim(p_email))
        or recipient_email in (
            select recipient_email from argus_private.access_request_mail
            where recipient_user_id=p_user_id
        );
    -- The original address stays bound until the Auth FK deletes it; a late send still gets erased.
end;
$$;
revoke all on function argus_private.forget_personal_invitations(uuid, text)
    from public, anon, authenticated, service_role;

create or replace function argus_private.erase_personal_invite_sends()
returns trigger language plpgsql security definer set search_path = ''
as $$
begin
    perform argus_private.forget_personal_invitations(old.id, old.email);
    return old;
end;
$$;

create or replace function argus_private.deletion_finish(p_user_id uuid, p_actor_hash text)
returns void
language plpgsql security definer
set search_path = ''
as $$
declare
  v_email text;
  v_threads text[];
  v_blocker text;
begin
  perform argus_private.require_deletion_writer();
  if current_user <> 'postgres' then
    raise exception 'account_deletion_writer_required' using errcode = '42501';
  end if;
  perform argus_private.defer_deletion_keys();
  select email into v_email from auth.users where id = p_user_id;
  perform argus_private.forget_personal_invitations(p_user_id, v_email);

  -- Again here, for a plan write that committed after the data step.
  perform argus_private.deletion_remove_households_and_plans(p_user_id);

  -- 6: feedback keeps no email or user id.
  update public.feedback
     set context = context - 'account_email' - 'user_id' - 'email'
   where (user_id = p_user_id or (v_email is not null and context ->> 'account_email' = v_email))
     and context is not null;

  -- Outside the foreign keys.
  select array_agg(id::text) into v_threads from public.conversations where user_id = p_user_id;
  if v_threads is not null then
    delete from public.checkpoint_writes where thread_id = any(v_threads);
    delete from public.checkpoint_blobs where thread_id = any(v_threads);
    delete from public.checkpoints where thread_id = any(v_threads);
  end if;
  delete from public.argus_memory_vectors where payload ->> 'user_id' = p_user_id::text;
  if v_email is not null then
    delete from public.private_alpha_allowlist where lower(email) = lower(v_email);
  end if;
  delete from public.visitor_usage_counters
   where visitor_key in ('user:' || p_user_id::text, 'session:' || p_user_id::text);
  if p_actor_hash is not null then
    delete from public.guest_funnel_milestones where subject_key = p_actor_hash;
  end if;

  set constraints all immediate;

  -- Nothing that would block the Admin API delete, or keep the id, is left.
  v_blocker := case
    when exists (select 1 from public.financial_plan_definition_revisions where owner_id = p_user_id or actor_id = p_user_id)
      then 'financial_plan_definition_revisions'
    when exists (select 1 from public.financial_plan_links where activity_owner_id = p_user_id)
      then 'financial_plan_links.activity_owner_id'
    when exists (select 1 from public.financial_goal_allocation_revisions where account_owner_id = p_user_id)
      then 'financial_goal_allocation_revisions.account_owner_id'
    when exists (select 1 from public.financial_activity_memberships where record_owner_id = p_user_id and user_id <> p_user_id)
      then 'financial_activity_memberships.record_owner_id'
    when exists (select 1 from public.financial_activity_memberships where user_id = p_user_id and record_owner_id <> p_user_id)
      then 'retain_foreign_activity'
    when exists (select 1 from public.financial_record_revisions where reversal_of_owner_id = p_user_id and user_id <> p_user_id)
      then 'financial_record_revisions.reversal_of_owner_id'
    when exists (select 1 from public.financial_asset_changes where recorded_by = p_user_id and user_id <> p_user_id)
      then 'financial_asset_changes.recorded_by'
    else null end;
  if v_blocker is not null then
    raise exception 'account_deletion_blocker_left: %', v_blocker using errcode = '55000';
  end if;
end;
$$;


commit;
