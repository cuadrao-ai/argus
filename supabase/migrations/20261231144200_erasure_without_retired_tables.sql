begin;

set local lock_timeout = '5s';
set local statement_timeout = '60s';

-- Refuse to remove erasure paths while any retired data remains. The locks
-- prevent a write from crossing the emptiness check before the replacement.
do $$
declare
  v_tables constant regclass[] := array[
    'argus_private.invite_code_digests'::regclass,
    'public.argus_memory_vectors'::regclass,
    'public.beta_admissions'::regclass,
    'public.beta_invitations'::regclass,
    'public.beta_invite_quota_grants'::regclass,
    'public.chat_turn_lifecycles'::regclass,
    'public.checkpoint_blobs'::regclass,
    'public.checkpoint_migrations'::regclass,
    'public.checkpoint_writes'::regclass,
    'public.checkpoints'::regclass,
    'public.conversation_read_states'::regclass,
    'public.conversations'::regclass,
    'public.financial_budgets'::regclass,
    'public.financial_debt_plans'::regclass,
    'public.financial_expectations'::regclass,
    'public.financial_goal_allocation_revisions'::regclass,
    'public.financial_goal_allocations'::regclass,
    'public.financial_goals'::regclass,
    'public.financial_plan_definition_revisions'::regclass,
    'public.financial_plan_links'::regclass,
    'public.financial_plan_receipts'::regclass,
    'public.financial_plan_responsibilities'::regclass,
    'public.financial_plan_selections'::regclass,
    'public.financial_shortcut_device_tokens'::regclass,
    'public.financial_source_gmail_senders'::regclass,
    'public.guest_funnel_milestones'::regclass,
    'public.guest_workspace_handoffs'::regclass,
    'public.guest_workspaces'::regclass,
    'public.household_account_grants'::regclass,
    'public.household_command_receipts'::regclass,
    'public.household_deletion_events'::regclass,
    'public.household_invitations'::regclass,
    'public.household_members'::regclass,
    'public.household_plan_archived_activities'::regclass,
    'public.household_plan_archived_allocations'::regclass,
    'public.household_plan_archived_claims'::regclass,
    'public.household_plan_bindings'::regclass,
    'public.household_plan_participants'::regclass,
    'public.household_plan_receipts'::regclass,
    'public.households'::regclass,
    'public.invite_referrals'::regclass,
    'public.invite_sender_refs'::regclass,
    'public.messages'::regclass,
    'public.visitor_usage_counters'::regclass
  ];
  v_table regclass;
  v_has_rows boolean;
  v_nonempty text[] := '{}';
begin
  foreach v_table in array v_tables loop
    if v_table = 'public.checkpoint_migrations'::regclass then
      continue;
    end if;
    execute format('lock table %s in share mode', v_table);
    execute format('select exists(select 1 from %s)', v_table) into v_has_rows;
    if v_has_rows then
      v_nonempty := array_append(v_nonempty, v_table::text);
    end if;
  end loop;
  if cardinality(v_nonempty) > 0 then
    raise exception 'retired tables are not empty: %', array_to_string(v_nonempty, ', ')
      using errcode = '55000';
  end if;
end;
$$;

create or replace function argus_private.deletion_finish(p_user_id uuid, p_actor_hash text)
returns void
language plpgsql security definer
set search_path = ''
as $$
declare
  v_email text;
  v_blocker text;
begin
  perform argus_private.require_deletion_writer();
  if current_user <> 'postgres' then
    raise exception 'account_deletion_writer_required' using errcode = '42501';
  end if;
  perform argus_private.defer_deletion_keys();
  select email into v_email from auth.users where id = p_user_id;
  perform argus_private.forget_personal_invitations(p_user_id, v_email);

  -- 6: feedback keeps no email or user id.
  update public.feedback
     set context = context - 'account_email' - 'user_id' - 'email'
   where (user_id = p_user_id or (v_email is not null and context ->> 'account_email' = v_email))
     and context is not null;

  if v_email is not null then
    delete from public.private_alpha_allowlist where lower(email) = lower(v_email);
  end if;

  set constraints all immediate;

  -- Nothing that would block the Admin API delete, or keep the id, is left.
  v_blocker := case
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
