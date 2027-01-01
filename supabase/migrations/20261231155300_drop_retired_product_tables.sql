begin;

set local lock_timeout = '5s';
set local statement_timeout = '60s';

-- No changes before every data-bearing retired table is empty.
lock table
    argus_private.invite_code_digests,
    public.argus_memory_vectors,
    public.beta_admissions,
    public.beta_invite_quota_grants,
    public.chat_turn_lifecycles,
    public.checkpoint_blobs,
    public.checkpoint_migrations,
    public.checkpoint_writes,
    public.checkpoints,
    public.conversation_read_states,
    public.financial_goal_allocations,
    public.financial_plan_links,
    public.financial_plan_receipts,
    public.financial_plan_responsibilities,
    public.financial_plan_selections,
    public.financial_shortcut_device_tokens,
    public.financial_source_gmail_senders,
    public.guest_funnel_milestones,
    public.guest_workspace_handoffs,
    public.household_account_grants,
    public.household_command_receipts,
    public.household_deletion_events,
    public.household_plan_archived_activities,
    public.household_plan_archived_allocations,
    public.household_plan_archived_claims,
    public.household_plan_participants,
    public.household_plan_receipts,
    public.invite_sender_refs,
    public.visitor_usage_counters,
    public.financial_goal_allocation_revisions,
    public.guest_workspaces,
    public.invite_referrals,
    public.messages,
    public.beta_invitations,
    public.conversations,
    public.household_invitations,
    public.household_plan_bindings,
    public.financial_budgets,
    public.financial_debt_plans,
    public.financial_expectations,
    public.financial_goals,
    public.financial_plan_definition_revisions,
    public.household_members,
    public.households
    in access exclusive mode;

do $$
declare
    v_table regclass;
    v_has_rows boolean;
begin
    foreach v_table in array array[
        'argus_private.invite_code_digests'::regclass,
        'public.argus_memory_vectors'::regclass,
        'public.beta_admissions'::regclass,
        'public.beta_invite_quota_grants'::regclass,
        'public.chat_turn_lifecycles'::regclass,
        'public.checkpoint_blobs'::regclass,
        'public.checkpoint_writes'::regclass,
        'public.checkpoints'::regclass,
        'public.conversation_read_states'::regclass,
        'public.financial_goal_allocations'::regclass,
        'public.financial_plan_links'::regclass,
        'public.financial_plan_receipts'::regclass,
        'public.financial_plan_responsibilities'::regclass,
        'public.financial_plan_selections'::regclass,
        'public.financial_shortcut_device_tokens'::regclass,
        'public.financial_source_gmail_senders'::regclass,
        'public.guest_funnel_milestones'::regclass,
        'public.guest_workspace_handoffs'::regclass,
        'public.household_account_grants'::regclass,
        'public.household_command_receipts'::regclass,
        'public.household_deletion_events'::regclass,
        'public.household_plan_archived_activities'::regclass,
        'public.household_plan_archived_allocations'::regclass,
        'public.household_plan_archived_claims'::regclass,
        'public.household_plan_participants'::regclass,
        'public.household_plan_receipts'::regclass,
        'public.invite_sender_refs'::regclass,
        'public.visitor_usage_counters'::regclass,
        'public.financial_goal_allocation_revisions'::regclass,
        'public.guest_workspaces'::regclass,
        'public.invite_referrals'::regclass,
        'public.messages'::regclass,
        'public.beta_invitations'::regclass,
        'public.conversations'::regclass,
        'public.household_invitations'::regclass,
        'public.household_plan_bindings'::regclass,
        'public.financial_budgets'::regclass,
        'public.financial_debt_plans'::regclass,
        'public.financial_expectations'::regclass,
        'public.financial_goals'::regclass,
        'public.financial_plan_definition_revisions'::regclass,
        'public.household_members'::regclass,
        'public.households'::regclass
    ] loop
        execute format('select exists(select 1 from %s)', v_table) into v_has_rows;
        if v_has_rows then
            raise exception 'retired table is not empty: %', v_table using errcode = '55000';
        end if;
    end loop;
end;
$$;

-- Anonymous sessions still cannot read or write profiles.
drop policy if exists profiles_guest_session_active on public.profiles;
create policy profiles_guest_session_active on public.profiles as restrictive
    for all to authenticated
    using ((select auth.jwt() ->> 'is_anonymous') is distinct from 'true')
    with check ((select auth.jwt() ->> 'is_anonymous') is distinct from 'true');

drop trigger if exists bind_guest_signup_handoff on auth.users;
drop trigger if exists finalize_linked_guest_identity on auth.users;

create or replace function argus_private.defer_deletion_keys()
returns void
language plpgsql
set search_path = ''
as $$
begin
  set constraints
    public.financial_records_account_id_user_id_fkey,
    public.financial_record_revisions_record_id_user_id_fkey,
    public.financial_purchase_revision_owner_fk,
    public.financial_activity_revisions_activity_id_user_id_fkey,
    public.financial_activity_membership_revision_fk,
    public.financial_activity_memberships_activity_id_user_id_fkey,
    public.financial_activity_current_revision_fk,
    public.financial_activity_original_record_revision,
    public.financial_payment_return_original_owner_fk
  deferred;
end;
$$;

delete from argus_private.business_custody_deferred_keys
where constraint_name = 'conversations_owner_space_fkey';

-- These two retired policies and their foreign-key targets point at each
-- other. All three relations are locked and dropped in this transaction.
drop policy conversations_guest_session_active on public.conversations;
drop policy messages_guest_session_active on public.messages;

-- Children first. A dependency not named here stops the transaction.
drop table argus_private.invite_code_digests;
drop table public.argus_memory_vectors;
drop table public.beta_admissions;
drop table public.beta_invite_quota_grants;
drop table public.chat_turn_lifecycles;
drop table public.checkpoint_blobs;
drop table public.checkpoint_migrations;
drop table public.checkpoint_writes;
drop table public.checkpoints;
drop table public.conversation_read_states;
drop table public.financial_goal_allocations;
drop table public.financial_plan_links;
drop table public.financial_plan_receipts;
drop table public.financial_plan_responsibilities;
drop table public.financial_plan_selections;
drop table public.financial_shortcut_device_tokens;
drop table public.financial_source_gmail_senders;
drop table public.guest_funnel_milestones;
drop table public.guest_workspace_handoffs;
drop table public.household_account_grants;
drop table public.household_command_receipts;
drop table public.household_deletion_events;
drop table public.household_plan_archived_activities;
drop table public.household_plan_archived_allocations;
drop table public.household_plan_archived_claims;
drop table public.household_plan_participants;
drop table public.household_plan_receipts;
drop table public.invite_sender_refs;
drop table public.visitor_usage_counters;
drop table public.financial_goal_allocation_revisions;
drop table public.guest_workspaces;
drop table public.invite_referrals;
drop table public.messages;
drop table public.beta_invitations;
drop table public.conversations;
drop table public.household_invitations;
drop table public.household_plan_bindings;
drop table public.financial_budgets;
drop table public.financial_debt_plans;
drop table public.financial_expectations;
drop table public.financial_goals;
drop table public.financial_plan_definition_revisions;
drop table public.household_members;
drop table public.households;

drop function if exists argus_private.deletion_remove_households_and_plans(uuid);
drop function if exists argus_private.forget_invite_party(uuid);
drop function if exists argus_private.conversation_is_personal(uuid);
drop function if exists argus_private.financial_activity_is_personal(uuid);
drop function if exists argus_private.valid_guest_pending_action(jsonb,uuid);
drop function if exists argus_private.stamp_archived_claim_created_at();
drop function if exists argus_private.bind_guest_signup_handoff();
drop function if exists argus_private.finalize_linked_guest_identity();
drop function if exists public.bind_new_guest_conversation();
drop function if exists public.protect_guest_workspace_policy_fields();
drop function if exists public.record_goal_allocation_revision();
drop function if exists public.record_plan_definition_revision();
drop function if exists argus_private.refuse_business_account_grant();
drop function if exists argus_private.reset_plan_participant_seniority();
drop function if exists public.default_plan_activity_owner();

commit;
