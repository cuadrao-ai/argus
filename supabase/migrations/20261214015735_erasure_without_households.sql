begin;

set local lock_timeout = '5s';
set local statement_timeout = '60s';

-- #2815: account erasure removes the person's Household and personal-plan rows
-- instead of handing them to the remaining members. Shared activity groups
-- still move to one placeholder each. No table is dropped here.

-- The one function that names a Household table. Children go first: a
-- RESTRICT key is checked at once, even when it is deferred.
create function argus_private.deletion_remove_households_and_plans(p_user_id uuid)
returns void
language plpgsql security definer
set search_path = ''
as $$
declare
  v_memberships uuid[];
  v_bindings uuid[];
  v_whole uuid[];
begin
  perform argus_private.require_deletion_writer();
  if current_user <> 'postgres' then
    raise exception 'account_deletion_writer_required' using errcode = '42501';
  end if;
  select coalesce(array_agg(id), '{}') into v_memberships
    from public.household_members where user_id = p_user_id;
  select coalesce(array_agg(id), '{}') into v_bindings
    from public.household_plan_bindings where owner_user_id = p_user_id;
  -- A household nobody else ever joined goes whole.
  select coalesce(array_agg(h.id), '{}') into v_whole
    from public.households h
   where exists (select 1 from public.household_members m
                  where m.household_id = h.id and m.user_id = p_user_id)
     and not exists (select 1 from public.household_members m
                      where m.household_id = h.id and m.user_id <> p_user_id);

  delete from public.household_plan_archived_allocations a
   where a.binding_id = any(v_bindings)
      or exists (
        select 1 from public.financial_goal_allocation_revisions r
         where r.allocation_id = a.allocation_id and r.revision = a.revision
           and (r.goal_owner_id = p_user_id or r.account_owner_id = p_user_id
                or r.contributor_membership_id = any(v_memberships)
                or r.binding_id = any(v_bindings)));
  delete from public.financial_goal_allocation_revisions
   where goal_owner_id = p_user_id or account_owner_id = p_user_id
      or contributor_membership_id = any(v_memberships)
      or binding_id = any(v_bindings);
  delete from public.financial_goal_allocations
   where goal_owner_id = p_user_id or account_owner_id = p_user_id
      or contributor_membership_id = any(v_memberships);
  delete from public.household_plan_archived_claims
   where binding_id = any(v_bindings) or activity_owner_id = p_user_id;
  delete from public.household_plan_archived_activities
   where binding_id = any(v_bindings) or activity_owner_id = p_user_id;
  delete from public.household_plan_receipts
   where binding_id = any(v_bindings) or actor_id = p_user_id
      or membership_id = any(v_memberships);
  delete from public.household_plan_participants
   where binding_id = any(v_bindings) or membership_id = any(v_memberships);
  -- A claim on an activity with one of the person's legs names their accounts.
  delete from public.financial_plan_links l
   where l.user_id = p_user_id or l.activity_owner_id = p_user_id
      or l.contributor_membership_id = any(v_memberships)
      or exists (select 1 from public.financial_activity_memberships m
                  where m.activity_id = l.activity_id and m.record_owner_id = p_user_id);
  delete from public.financial_plan_responsibilities
   where owner_id = p_user_id or membership_id = any(v_memberships);
  delete from public.household_plan_bindings where id = any(v_bindings);
  delete from public.financial_budgets where user_id = p_user_id;
  delete from public.financial_expectations where user_id = p_user_id;
  delete from public.financial_goals where user_id = p_user_id;
  delete from public.financial_debt_plans where user_id = p_user_id;
  delete from public.financial_plan_definition_revisions where owner_id = p_user_id;
  update public.financial_plan_definition_revisions set actor_id = null
   where actor_id = p_user_id;

  delete from public.household_account_grants
   where owner_user_id = p_user_id
      or owner_membership_id = any(v_memberships)
      or recipient_membership_id = any(v_memberships);
  delete from public.household_command_receipts
   where actor_id = p_user_id or household_id = any(v_whole);
  delete from public.household_invitations
   where created_by = p_user_id or accepted_by = p_user_id;
  delete from public.household_members where id = any(v_memberships);
  delete from public.households where id = any(v_whole);
  update public.households set created_by = null where created_by = p_user_id;
  -- An active household needs an admin, and no one takes the person's place.
  update public.households
     set admin_user_id = null, status = 'closed', closed_at = coalesce(closed_at, now())
   where admin_user_id = p_user_id;
end;
$$;

revoke all on function argus_private.deletion_remove_households_and_plans(uuid)
  from public, anon, authenticated;

-- Placeholders are now only for activity groups shared with other people.
create or replace function argus_private.deletion_placeholder_units(p_user_id uuid)
returns table(unit_kind text, unit_id uuid, scope_kind text, scope_id uuid)
language sql stable security definer
set search_path = ''
as $$
  select 'group'::text, g.id, 'group'::text, g.id
    from (
      select m.activity_id as id from public.financial_activity_memberships m
       where m.user_id = p_user_id and m.record_owner_id <> p_user_id
      union
      select m.activity_id from public.financial_activity_memberships m
       where m.user_id <> p_user_id and m.record_owner_id = p_user_id
    ) g;
$$;

-- The group branch as before. The plan branch and the claim rewrites are gone:
-- the removal above runs before any unit is placed.
create or replace function argus_private.deletion_place_unit(
  p_user_id uuid, p_unit_kind text, p_unit_id uuid, p_placeholder_id uuid
)
returns boolean
language plpgsql security definer
set search_path = ''
as $$
declare
  v_from uuid[];
  v_to uuid[];
  v_used boolean := false;
begin
  perform argus_private.require_deletion_writer();
  if current_user <> 'postgres' then
    raise exception 'account_deletion_writer_required' using errcode = '42501';
  end if;
  if not exists (select 1 from argus_private.account_placeholders where id = p_placeholder_id)
     or not exists (select 1 from auth.users where id = p_placeholder_id) then
    raise exception 'account_deletion_placeholder_missing' using errcode = 'P0002';
  end if;
  if p_unit_kind is distinct from 'group' then
    raise exception 'account_deletion_unit_invalid' using errcode = '22023';
  end if;
  perform argus_private.defer_deletion_keys();

  -- One id map per placeholder for the whole transaction: a single-leg
  -- activity has its record's id, so the copies must too.
  create temp table if not exists deletion_id_map (placeholder_id uuid, old_id uuid, new_id uuid not null, primary key (placeholder_id, old_id)) on commit drop;
  create temp table if not exists deletion_copied (placeholder_id uuid, kind text, old_id uuid, primary key (placeholder_id, kind, old_id)) on commit drop;
  create temp table if not exists deletion_unit_ids (kind text, old_id uuid, primary key (kind, old_id)) on commit drop;
  create temp table if not exists deletion_fresh_ids (kind text, old_id uuid, primary key (kind, old_id)) on commit drop;
  truncate pg_temp.deletion_unit_ids, pg_temp.deletion_fresh_ids;

  if exists (select 1 from public.financial_activity_groups where id = p_unit_id and user_id = p_user_id) then
    insert into pg_temp.deletion_unit_ids values ('activity', p_unit_id) on conflict do nothing;
  else
    insert into pg_temp.deletion_unit_ids
    select distinct 'record', m.record_id from public.financial_activity_memberships m
     where m.activity_id = p_unit_id and m.record_owner_id = p_user_id
    on conflict do nothing;
  end if;

  -- The person's own legs in the copied activities, and the accounts they sit in.
  insert into pg_temp.deletion_unit_ids
  select distinct 'record', m.record_id from public.financial_activity_memberships m
   where m.activity_id in (select old_id from pg_temp.deletion_unit_ids where kind = 'activity')
     and m.user_id = p_user_id and m.record_owner_id = p_user_id
  on conflict do nothing;
  insert into pg_temp.deletion_unit_ids
  select distinct 'account', r.account_id from public.financial_records r
   where r.id in (select old_id from pg_temp.deletion_unit_ids where kind = 'record')
  on conflict do nothing;

  -- Activities and records move in place: they keep their ids, revisions
  -- and timestamps, because other people's legs name them by id.
  -- Accounts are copied (new ids), since an account also holds rows that go
  -- with the person. An id map per placeholder covers the account copies for
  -- the whole transaction, so units of one scope share one copy.
  insert into pg_temp.deletion_id_map
  select distinct p_placeholder_id, old_id, gen_random_uuid() from pg_temp.deletion_unit_ids
   where kind = 'account'
  on conflict do nothing;
  insert into pg_temp.deletion_fresh_ids
  select u.kind, u.old_id from pg_temp.deletion_unit_ids u
   where u.kind = 'account' and not exists (
     select 1 from pg_temp.deletion_copied c
      where c.placeholder_id = p_placeholder_id and c.kind = u.kind and c.old_id = u.old_id);
  insert into pg_temp.deletion_copied select p_placeholder_id, kind, old_id from pg_temp.deletion_fresh_ids;

  select array_agg(old_id order by old_id), array_agg(new_id order by old_id)
    into v_from, v_to
    from (
      select old_id, new_id from pg_temp.deletion_id_map where placeholder_id = p_placeholder_id
      union all select p_user_id, p_placeholder_id
    ) ids;

  -- The copy below names its columns, so a Business account would silently
  -- become a Personal account of the placeholder.
  if exists (
    select 1 from public.financial_accounts a
      join pg_temp.deletion_unit_ids u on u.kind = 'account' and u.old_id = a.id
     where a.owner_space_id is not null
  ) then
    raise exception 'business_account_in_copy' using errcode = 'P0001';
  end if;

  insert into public.financial_accounts
      (id, user_id, space_id, type, currency, nickname, archived, ownership_share_bps, version, created_at, updated_at)
  select m.new_id, p_placeholder_id, a.space_id, a.type, a.currency, null, a.archived,
         a.ownership_share_bps, 1, a.created_at, now()
    from public.financial_accounts a
    join pg_temp.deletion_id_map m on m.placeholder_id = p_placeholder_id and m.old_id = a.id
    join pg_temp.deletion_fresh_ids f on f.kind = 'account' and f.old_id = a.id;

  -- The person's own receipts and import coverage on the moving rows go with
  -- them (their keys are not deferrable and name the person).
  delete from public.financial_activity_receipts
   where user_id = p_user_id
     and activity_id in (select old_id from pg_temp.deletion_unit_ids where kind = 'activity');
  delete from public.financial_operation_receipts
   where user_id = p_user_id
     and record_id in (select old_id from pg_temp.deletion_unit_ids where kind = 'record');
  delete from public.financial_observation_coverage
   where user_id = p_user_id
     and (activity_id in (select old_id from pg_temp.deletion_unit_ids where kind = 'record')
          or observation_id in (select old_id from pg_temp.deletion_unit_ids where kind = 'record'));

  update public.financial_activity_groups
     set user_id = p_placeholder_id
   where id in (select old_id from pg_temp.deletion_unit_ids where kind = 'activity')
     and user_id = p_user_id;
  update public.financial_activity_revisions
     set user_id = p_placeholder_id
   where activity_id in (select old_id from pg_temp.deletion_unit_ids where kind = 'activity')
     and user_id = p_user_id;
  update public.financial_records r
     set user_id = p_placeholder_id, account_id = m.new_id
    from pg_temp.deletion_id_map m
   where r.id in (select old_id from pg_temp.deletion_unit_ids where kind = 'record')
     and r.user_id = p_user_id
     and m.placeholder_id = p_placeholder_id and m.old_id = r.account_id;
  -- Kept history holds amount, date, category and currency: notes, source ids
  -- and correction reasons are dropped and recorded_by cleared. purchase_* and
  -- reversal_* are generated from details; a link to one of the person's own
  -- activities that did not move with this placeholder is dropped.
  update public.financial_record_revisions rr
     set user_id = p_placeholder_id,
         recorded_by = null,
         reason = null,
         details = argus_private.deletion_rewrite_ids(
           (case when rr.details ? 'reversal_of_activity_id'
                      and coalesce((rr.details ->> 'reversal_of_owner_id')::uuid, rr.user_id) = p_user_id
                      and not exists (select 1 from public.financial_activity_groups g
                                       where g.id = (rr.details ->> 'reversal_of_activity_id')::uuid
                                         and g.user_id = p_placeholder_id)
                 then rr.details - 'reversal_of_activity_id' - 'reversal_of_revision' - 'reversal_of_owner_id'
                 else rr.details end)
           - (case when rr.details ? 'purchase_activity_id'
                        and not exists (select 1 from public.financial_activity_groups g
                                         where g.id = (rr.details ->> 'purchase_activity_id')::uuid
                                           and g.user_id = p_placeholder_id)
                   then array['purchase_activity_id', 'purchase_revision'] else array[]::text[] end)
           - 'note' - 'source_id',
           v_from, v_to)
   where rr.record_id in (select old_id from pg_temp.deletion_unit_ids where kind = 'record')
     and rr.user_id = p_user_id;
  update public.financial_activity_memberships
     set user_id = p_placeholder_id
   where activity_id in (select old_id from pg_temp.deletion_unit_ids where kind = 'activity')
     and user_id = p_user_id;
  update public.financial_activity_memberships
     set record_owner_id = p_placeholder_id
   where record_id in (select old_id from pg_temp.deletion_unit_ids where kind = 'record')
     and record_owner_id = p_user_id;

  v_used := exists (select 1 from pg_temp.deletion_unit_ids);

  set constraints all immediate;
  return v_used;
end;
$$;

-- The Household and plan statements become one call to the removal, and the
-- blockers it settles leave the final check.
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

  -- Outside the FKs (Marcus's design note, section 3).
  select array_agg(id::text) into v_threads from public.conversations where user_id = p_user_id;
  if v_threads is not null then
    delete from public.checkpoint_writes where thread_id = any(v_threads);
    delete from public.checkpoint_blobs where thread_id = any(v_threads);
    delete from public.checkpoints where thread_id = any(v_threads);
  end if;
  delete from public.argus_memory_vectors where payload ->> 'user_id' = p_user_id::text;
  if v_email is not null then
    delete from public.private_alpha_allowlist where lower(email) = lower(v_email);
    delete from public.private_alpha_access_welcome_claims where lower(recipient_email) = lower(v_email);
    delete from public.private_alpha_access_welcome_deliveries where lower(recipient_email) = lower(v_email);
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

-- Household invitations now go with the removal above.
create or replace function argus_private.forget_invite_party(p_user_id uuid)
returns void
language plpgsql security definer
set search_path = ''
as $$
declare
  v_ref uuid;
begin
  if p_user_id is null then
    raise exception 'account_deletion_user_required' using errcode = '22023';
  end if;
  select ref into v_ref from public.invite_sender_refs where user_id = p_user_id;
  update public.invite_referrals
     set sender_ref = gen_random_uuid()  -- volatile: a new value for each row
   where sender_user_id = p_user_id
      or (v_ref is not null and sender_ref = v_ref);
  update public.invite_referrals set sender_user_id = null where sender_user_id = p_user_id;
  update public.invite_referrals set acceptor_user_id = null where acceptor_user_id = p_user_id;
  delete from public.invite_sender_refs where user_id = p_user_id;
  update public.beta_invitations
     set revoked_at = now()
   where created_by = p_user_id
     and kind = 'beta'
     and revoked_at is null
     and use_count < max_uses;
  update public.beta_invitations set created_by = null where created_by = p_user_id;
  update public.beta_invite_quota_grants set granted_by = null where granted_by = p_user_id;
end;
$$;

-- Only the hand-over re-keyed Household rows, so their keys need no deferral.
create or replace function argus_private.defer_deletion_keys()
returns void
language plpgsql
set search_path = ''
as $$
begin
  set constraints
    public.financial_plan_links_budget_id_user_id_fkey,
    public.financial_plan_links_expectation_id_user_id_fkey,
    public.financial_plan_links_goal_id_user_id_fkey,
    public.financial_plan_links_debt_plan_id_user_id_fkey,
    public.financial_plan_links_binding_id_user_id_fkey,
    public.financial_plan_links_activity_id_activity_revision_activit_fkey,
    public.financial_goal_allocations_goal_id_goal_owner_id_fkey,
    public.financial_goal_allocations_binding_id_goal_owner_id_fkey,
    public.financial_goal_allocation_revisions_goal_id_goal_owner_id_fkey,
    public.financial_goal_allocation_revi_account_id_account_owner_id_fkey,
    public.financial_plan_responsibiliti_kind_definition_id_owner_id__fkey,
    public.financial_debt_plans_debt_account_id_user_id_fkey,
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

-- The hand-over, the archive pass-on and the plan re-keying.
drop function argus_private.deletion_hand_over_plans(uuid, uuid);
drop function argus_private.deletion_pass_on_archives(uuid);
drop function argus_private.deletion_drop_binding(uuid, uuid);
drop function argus_private.deletion_rekey_binding(uuid, uuid, uuid, uuid, uuid);
drop function argus_private.deletion_activity_household(uuid);

-- They checked shared plan rows that only the removed Household code wrote.
drop trigger shared_allocation_binding on public.financial_goal_allocations;
drop trigger shared_claim_binding on public.financial_plan_links;
drop function public.validate_shared_allocation_binding();
drop function public.validate_shared_claim_binding();

-- A function body holds no dependency on what it names, so refuse to commit
-- while a function other than the removal names a Household table, or any
-- function names one dropped above.
do $$
declare
  v_left text;
begin
  select string_agg(p.oid::regprocedure::text, ', ' order by p.oid::regprocedure::text)
    into v_left
    from pg_catalog.pg_proc as p
    join pg_catalog.pg_namespace as n on n.oid = p.pronamespace
   where n.nspname in ('public', 'argus_private')
     and ((p.proname <> 'deletion_remove_households_and_plans'
           and p.prosrc ~ '\mpublic\.household')
          or p.prosrc ~ (
            '\m('
            || 'deletion_hand_over_plans|deletion_pass_on_archives|deletion_drop_binding|'
            || 'deletion_rekey_binding|deletion_activity_household|'
            || 'validate_shared_allocation_binding|validate_shared_claim_binding'
            || ')\M'
          ));
  if v_left is not null then
    raise exception 'a function still names a Household table or a dropped function: %', v_left;
  end if;
end;
$$;

commit;
