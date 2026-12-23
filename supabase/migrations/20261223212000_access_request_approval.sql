begin;

-- Do not discard delivery evidence if a retired table was used.
do $$
begin
    if exists (select 1 from public.private_alpha_access_welcome_claims)
        or exists (select 1 from public.private_alpha_access_welcome_deliveries) then
        raise exception 'access_welcome_records_remain';
    end if;
end;
$$;

drop function public.claim_private_alpha_access_welcome(text, text, text, text);
drop function public.complete_private_alpha_access_welcome(text, text, text, text, text, uuid);
drop function public.release_expired_private_alpha_access_welcome_claims(timestamptz);
drop table public.private_alpha_access_welcome_claims;
drop table public.private_alpha_access_welcome_deliveries;

create table argus_private.access_request_mail (
    recipient_email text primary key references public.private_alpha_allowlist(email) on delete cascade,
    request_id uuid not null unique default gen_random_uuid(),
    notice_decided boolean not null default false,
    approval_key uuid,
    approval_key_at timestamptz,
    approval_claim_id uuid,
    approval_claim_until timestamptz,
    approval_outcome text check (approval_outcome in ('accepted', 'failed', 'uncertain')),
    check ((approval_key is null) = (approval_key_at is null)),
    check ((approval_claim_id is null) = (approval_claim_until is null)),
    check (approval_key is not null or (
        approval_claim_id is null and approval_outcome is null
    ))
);
alter table argus_private.access_request_mail enable row level security;
revoke all on argus_private.access_request_mail from public, anon, authenticated, service_role;

-- Anonymous count stays even if an address is erased.
create table argus_private.access_request_notice_days (
    day date primary key,
    reservations integer not null check (reservations > 0)
);
alter table argus_private.access_request_notice_days enable row level security;
revoke all on argus_private.access_request_notice_days from public, anon, authenticated, service_role;

create function public.request_private_alpha_access(p_email text, p_language text, p_notice boolean)
returns uuid
language plpgsql security definer
set search_path = ''
as $$
declare
    v_email text;
    v_id uuid;
begin
    insert into public.private_alpha_allowlist(email, role, language)
    values (lower(btrim(p_email)), 'requested', p_language)
    on conflict (email) do nothing
    returning email into v_email;
    if found and p_notice then
        insert into argus_private.access_request_mail(recipient_email)
        values (v_email)
        returning request_id into v_id;
    end if;
    return v_id;
end;
$$;

create function public.reserve_access_request_notice(p_request_id uuid, p_limit integer)
returns text
language plpgsql security definer
set search_path = ''
as $$
declare
    v_email text;
begin
    select a.email into v_email
    from public.private_alpha_allowlist a
    join argus_private.access_request_mail m on m.recipient_email = a.email
    where m.request_id = p_request_id and a.role = 'requested' and a.disabled_at is null
    for update of a;
    if not found then return null; end if;

    update argus_private.access_request_mail
    set notice_decided = true
    where request_id = p_request_id and not notice_decided;
    if not found or coalesce(p_limit, 0) < 1 then return null; end if;

    insert into argus_private.access_request_notice_days(day, reservations)
    values ((now() at time zone 'UTC')::date, 1)
    on conflict (day) do update
        set reservations = access_request_notice_days.reservations + 1
        where access_request_notice_days.reservations < p_limit;
    if not found then return null; end if;
    return v_email;
end;
$$;

create function public.read_access_approval(p_request_id uuid)
returns jsonb
language sql stable security definer
set search_path = ''
as $$
    select jsonb_build_object('email', a.email, 'state',
        case
            when a.role = 'requested' then 'waiting'
            when a.role = 'user' and m.approval_key is not null
                and m.approval_outcome is distinct from 'accepted'
                and (m.approval_claim_until is null or m.approval_claim_until <= now())
                then 'mail_failed'
            else 'already_approved'
        end)
    from public.private_alpha_allowlist a
    join argus_private.access_request_mail m on m.recipient_email = a.email
    where m.request_id = p_request_id and a.disabled_at is null;
$$;

create function public.reserve_access_approval(p_request_id uuid)
returns jsonb
language plpgsql security definer
set search_path = ''
as $$
declare
    v_account public.private_alpha_allowlist%rowtype;
    v_mail argus_private.access_request_mail%rowtype;
    v_now timestamptz;
begin
    -- Lock the allowlist first, as account erasure does.
    select a.* into v_account
    from public.private_alpha_allowlist a
    join argus_private.access_request_mail m on m.recipient_email = a.email
    where m.request_id = p_request_id and a.disabled_at is null
    for update of a;
    if not found then return null; end if;

    select * into v_mail from argus_private.access_request_mail
    where request_id = p_request_id for update;
    if not found then return null; end if;
    v_now := clock_timestamp();

    if v_account.role = 'requested' then
        update public.private_alpha_allowlist
        set role = 'user'
        where email = v_account.email and role = 'requested' and disabled_at is null;
        if not found then return null; end if;
    elsif v_account.role <> 'user' or v_mail.approval_key is null then
        return public.read_access_approval(p_request_id);
    end if;
    if v_mail.approval_outcome = 'accepted' or v_mail.approval_claim_until > v_now then
        return public.read_access_approval(p_request_id);
    end if;

    if v_mail.approval_key is null or v_mail.approval_outcome = 'failed' then
        v_mail.approval_key := gen_random_uuid();
        v_mail.approval_key_at := v_now;
        v_mail.approval_outcome := null;
    else
        -- An unrecorded result could be accepted. Never renew its send identity
        -- outside the bounded idempotency window, including the send lease.
        if v_mail.approval_key_at <= v_now - interval '23 hours 58 minutes' then
            return public.read_access_approval(p_request_id);
        end if;
        v_mail.approval_outcome := 'uncertain';
    end if;

    update argus_private.access_request_mail set
        approval_key = v_mail.approval_key,
        approval_key_at = v_mail.approval_key_at,
        approval_outcome = v_mail.approval_outcome,
        approval_claim_id = gen_random_uuid(),
        approval_claim_until = v_now + interval '2 minutes'
    where request_id = p_request_id
    returning * into v_mail;

    return jsonb_build_object('email', v_account.email, 'language', v_account.language,
        'claim_id', v_mail.approval_claim_id, 'send_key', v_mail.approval_key);
end;
$$;

create function public.complete_access_approval(p_request_id uuid, p_claim_id uuid, p_outcome text)
returns boolean
language plpgsql security definer
set search_path = ''
as $$
begin
    if p_outcome is null or p_outcome not in ('accepted', 'failed', 'uncertain') then
        raise exception 'invalid_access_approval_outcome';
    end if;
    update argus_private.access_request_mail
        set approval_outcome = case
                when approval_outcome = 'uncertain' and p_outcome <> 'accepted'
                    then 'uncertain'
                else p_outcome
            end,
            approval_claim_id = null,
            approval_claim_until = null
        where request_id = p_request_id and approval_claim_id = p_claim_id;
    return found;
end;
$$;

revoke all on function public.request_private_alpha_access(text, text, boolean),
    public.reserve_access_request_notice(uuid, integer),
    public.read_access_approval(uuid),
    public.reserve_access_approval(uuid),
    public.complete_access_approval(uuid, uuid, text)
    from public, anon, authenticated, service_role;
grant execute on function public.request_private_alpha_access(text, text, boolean),
    public.reserve_access_request_notice(uuid, integer),
    public.read_access_approval(uuid),
    public.reserve_access_approval(uuid),
    public.complete_access_approval(uuid, uuid, text)
    to service_role;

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
