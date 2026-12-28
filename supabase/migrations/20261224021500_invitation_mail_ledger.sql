begin;

-- Keep Business reservations and their existing keys in place.
alter table argus_private.business_invite_sends
    alter column invite_id drop not null,
    alter column space_id drop not null,
    add column personal_sender_id uuid references auth.users(id) on delete set null,
    add column personal_recipient_email text,
    add constraint invitation_mail_scope check (
        (invite_id is not null and space_id is not null
            and personal_sender_id is null and personal_recipient_email is null)
        or (invite_id is null and space_id is null and not resend)
    ),
    add constraint personal_invitation_mail_address_normalized check (
        personal_recipient_email is null
        or (personal_recipient_email <> ''
            and personal_recipient_email = lower(btrim(personal_recipient_email)))
    );

create index invitation_mail_personal_day
    on argus_private.business_invite_sends(sent_at) where invite_id is null;
create index invitation_mail_personal_sender
    on argus_private.business_invite_sends(personal_sender_id)
    where personal_sender_id is not null;
create index invitation_mail_personal_address
    on argus_private.business_invite_sends(personal_recipient_email)
    where personal_recipient_email is not null;
create index invitation_mail_business_day
    on argus_private.business_invite_sends(space_id, sent_at) where space_id is not null;

-- The total limit serializes personal reservations and erasure together.
create function argus_private.lock_personal_invite_sends()
returns void language sql set search_path = ''
as $$ select pg_advisory_xact_lock(hashtextextended('personal_invite_sends', 0)); $$;
revoke all on function argus_private.lock_personal_invite_sends() from public, anon, authenticated;
grant execute on function argus_private.lock_personal_invite_sends() to service_role;

create function argus_private.forget_personal_invite_sends(p_user_id uuid, p_email text)
returns void language plpgsql security definer set search_path = ''
as $$
begin
    perform argus_private.lock_personal_invite_sends();
    update argus_private.business_invite_sends
    set personal_sender_id = case when personal_sender_id = p_user_id then null else personal_sender_id end,
        personal_recipient_email = case when personal_recipient_email = lower(btrim(p_email))
            then null else personal_recipient_email end
    where personal_sender_id = p_user_id or personal_recipient_email = lower(btrim(p_email));
end;
$$;
revoke all on function argus_private.forget_personal_invite_sends(uuid, text)
    from public, anon, authenticated, service_role;

-- Late reservations are erased at the actual Auth deletion too.
create function argus_private.erase_personal_invite_sends()
returns trigger language plpgsql security definer set search_path = ''
as $$
begin
    perform argus_private.forget_personal_invite_sends(old.id, old.email);
    return old;
end;
$$;
revoke all on function argus_private.erase_personal_invite_sends() from public, anon, authenticated, service_role;
create trigger erase_personal_invite_sends before delete on auth.users
    for each row execute function argus_private.erase_personal_invite_sends();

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
  perform argus_private.forget_personal_invite_sends(p_user_id, v_email);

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
