begin;

set local lock_timeout = '5s';
set local statement_timeout = '60s';

-- #2815: drop the retired backtest, research, public excerpt and memory tables,
-- and the chat, guest and usage functions that nothing calls.
-- No CASCADE: a dependency this file does not name stops the migration.

-- Triggers on kept tables that fire functions dropped below.
drop trigger if exists revoke_public_excerpts_on_conversation_purge on public.conversations;
drop trigger if exists revoke_public_excerpts_on_conversation_soft_delete on public.conversations;
drop trigger if exists revoke_public_excerpts_on_message_delete on public.messages;
drop trigger if exists guard_guest_memory_zero_state on public.guest_workspaces;
-- The welcome mail is gone, so nothing writes the delivery row this gate asks for.
drop trigger if exists require_private_alpha_access_welcome_delivery on public.private_alpha_allowlist;

-- Its argument is a backtest_jobs row, so it goes before the table.
drop function if exists argus_private.backtest_job_result_hydrateable;

-- Tables, children first. Their indexes, policies, triggers and keys go with them.
drop table if exists public.cost_ledger_entries;
drop table if exists public.public_excerpt_snapshots;
drop table if exists public.decision_notes;
drop table if exists public.evidence_artifacts;
-- ideas and idea_versions point at each other.
alter table if exists public.ideas drop constraint if exists ideas_active_version_id_fkey;
drop table if exists public.idea_versions;
drop table if exists public.ideas;
drop table if exists public.run_context_packets;
drop table if exists public.context_packets;
drop table if exists public.route_receipts;
drop table if exists public.collection_strategies;
drop table if exists public.collections;
drop table if exists public.backtest_jobs;
drop table if exists public.backtest_runs;
drop table if exists public.strategies;
drop table if exists public.memory_provenance;
drop table if exists public.memory_provider_projections;
drop table if exists public.memory_provider_cleanup;
drop table if exists public.memory_prompt_history;
drop table if exists public.memory_reconciliations;
drop table if exists public.memory_records;
drop table if exists public.memory_consent_actions;
drop table if exists public.memory_candidates;
drop table if exists public.memory_settings;

-- Functions. Each name has one definition, so the name alone identifies it.
-- Backtests.
drop function if exists public.admit_backtest_job;
drop function if exists public.delete_withheld_backtest_result;
drop function if exists public.finalize_direct_backtest_success;
drop function if exists public.finalize_backtest_completion;

-- Research and public excerpts.
drop function if exists public.upsert_current_decision_note;
drop function if exists public.prevent_evidence_artifact_immutable_update;
drop function if exists public.prevent_idea_version_immutable_update;
drop function if exists public.enforce_public_excerpt_source_is_live;
drop function if exists public.prevent_public_excerpt_immutable_update;
drop function if exists public.revoke_public_excerpts_for_deleted_source;

-- Memory.
drop function if exists argus_private.enforce_registered_memory_owner;
drop function if exists argus_private.guard_memory_record_delete;
drop function if exists argus_private.is_registered_memory_owner;
drop function if exists argus_private.lock_memory_record_lifecycle;
drop function if exists argus_private.memory_categories_are_valid;
drop function if exists argus_private.memory_sensitivity_flags_are_valid;
drop function if exists argus_private.protect_memory_child_identity;
drop function if exists argus_private.protect_memory_provider_cleanup_lifecycle;
drop function if exists argus_private.protect_memory_record_update;
drop function if exists argus_private.reject_immutable_memory_update;
drop function if exists argus_private.reserve_memory_provider_ref;
drop function if exists argus_private.validate_memory_consent_action;
drop function if exists argus_private.validate_memory_reconciliation_lifecycle;
drop function if exists argus_private.validate_memory_record_consent;
drop function if exists argus_private.guard_guest_memory_zero_state;

-- Chat turns and conversation activity. Callers go before the functions they call.
drop function if exists public.reconcile_stale_conversation_activity_turns;
drop function if exists public.reconcile_stale_chat_turns;
drop function if exists public.mutate_conversation_activity_read_state;
drop function if exists public.accept_chat_turn;
drop function if exists public.finalize_chat_turn;
drop function if exists public.transition_chat_turn;
drop function if exists public.append_conversation_message_settling_usage;
drop function if exists public.append_conversation_message;
drop function if exists public.update_conversation_message_artifact;

-- Guest conversations, handoff and cleanup.
drop function if exists public.bind_guest_conversation;
drop function if exists public.replace_empty_guest_conversation;
drop function if exists public.replace_guest_conversation;
drop function if exists public.claim_expired_guest_workspaces;
drop function if exists public.claim_guest_workspace_handoff_by_email;
drop function if exists public.claim_guest_workspace_handoff;
drop function if exists argus_private.claim_guest_workspace_handoff_by_email;
drop function if exists argus_private.claim_guest_workspace_handoff;
drop function if exists public.prepare_guest_workspace_handoff;
drop function if exists argus_private.prepare_guest_workspace_handoff;

-- Visitor usage, research usage and guest funnel milestones.
drop function if exists public.claim_research_usage;
drop function if exists public.release_research_usage;
drop function if exists public.settle_visitor_usage;
drop function if exists public.purge_expired_visitor_usage;
drop function if exists public.claim_guest_funnel_milestone;
drop function if exists public.purge_expired_guest_funnel_milestones;

-- Access approval gate. Its trigger is dropped above.
drop function if exists public.require_private_alpha_access_welcome_delivery;

-- Allowance settlement.
drop function if exists public.create_feedback_settling_usage;
drop function if exists argus_private.validated_usage_windows;

-- A function body holds no dependency on the tables it names, so refuse to
-- commit while any function still names a dropped table.
do $$
declare
  v_left text;
begin
  select string_agg(p.oid::regprocedure::text, ', ' order by p.oid::regprocedure::text)
    into v_left
    from pg_catalog.pg_proc as p
    join pg_catalog.pg_namespace as n on n.oid = p.pronamespace
   where n.nspname in ('public', 'argus_private')
     and p.prosrc ~ (
       '\mpublic\.('
       || 'backtest_jobs|backtest_runs|collection_strategies|collections|'
       || 'context_packets|cost_ledger_entries|decision_notes|evidence_artifacts|'
       || 'idea_versions|ideas|memory_candidates|memory_consent_actions|'
       || 'memory_prompt_history|memory_provenance|memory_provider_cleanup|'
       || 'memory_provider_projections|memory_reconciliations|memory_records|'
       || 'memory_settings|public_excerpt_snapshots|route_receipts|'
       || 'run_context_packets|strategies'
       || ')\M'
     );
  if v_left is not null then
    raise exception 'a function still names a dropped table: %', v_left;
  end if;
end;
$$;

commit;
