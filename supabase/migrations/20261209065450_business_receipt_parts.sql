-- A secondary receipt part belongs to a draft through its existing source link.
alter table public.business_draft_sources
    add column receipt_part boolean not null default false;
create unique index business_one_secondary_receipt_part
    on public.business_draft_sources (draft_id) where receipt_part;
create unique index business_one_owner_of_secondary_part
    on public.business_draft_sources (source_id) where receipt_part;

-- One immutable history entry records the part operation with its field evidence.
alter table public.business_draft_revisions
    add column part_change jsonb check (part_change is null or (
        jsonb_typeof(part_change) = 'object' and part_change ? 'action'
        and part_change->>'action' in ('added', 'joined', 'filled', 'separated')
    ));

create unique index business_part_capture_binding_idx
    on public.business_draft_revisions (space_id, (part_change->>'other_receipt_id'))
    where part_change->>'action'='added';

-- The surviving document keeps both filenames in the same search row.
-- Keep the view's OID, permissions and dependencies, and reuse its projection
-- rather than copying the other indexed facts.
do $migration$
declare
    source_view text := rtrim(pg_get_viewdef('argus_private.business_search_projection'::regclass), '; ');
begin
    execute format($view$
        create or replace view argus_private.business_search_projection with (security_invoker=true) as
        select r.space_id, r.kind, r.record_id, r.draft_id, r.receipt_id, r.expense_id,
            r.amount, r.amount_minor, r.currency, r.occurred_on, r.rnc, r.ncf, r.ecf, r.fiscal_digits,
            concat_ws(' ', r.folded, argus_private.business_search_fold(part.filename)) as folded,
            r.note, r.note_folded, r.sender, r.received_at
        from (%s) r
        left join lateral (
            select nullif(d.draft->>'filename', '') as filename
            from public.business_draft_sources l
            join public.business_sources s on s.space_id=l.space_id and s.id=l.source_id
            join public.financial_source_connections c
                on c.id=s.connection_id and c.owner_space_id=l.space_id
            join public.financial_document_extractions d
                on d.connection_id=c.id and d.user_id=c.user_id
            where r.kind = 'documents' and l.space_id=r.space_id
                and l.draft_id=r.draft_id and l.receipt_part
        ) part on true
        where r.kind <> 'documents' or not exists (
            select 1 from public.business_draft_sources l
            join public.business_sources s on s.space_id=l.space_id and s.id=l.source_id
            where l.space_id=r.space_id and l.receipt_part and s.connection_id=r.receipt_id
        )
    $view$, source_view);
end
$migration$;
drop trigger business_search_draft_source on public.business_draft_sources;
create trigger business_search_draft_source
after insert or delete or update of space_id, receipt_part on public.business_draft_sources
for each row execute function argus_private.business_search_on_draft_source();

-- The ordinary trigger refreshes the changed source; only changes to a part
-- also invalidate the remaining document's indexed words.
create function argus_private.business_search_on_part_link() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
    if tg_op <> 'INSERT' and old.receipt_part then
        perform argus_private.business_search_refresh_draft(old.draft_id, null);
    end if;
    if tg_op <> 'DELETE' and new.receipt_part
        and (tg_op = 'INSERT' or not old.receipt_part or new.draft_id <> old.draft_id)
    then
        perform argus_private.business_search_refresh_draft(new.draft_id, null);
    end if;
    return null;
end;
$$;
revoke all on function argus_private.business_search_on_part_link() from public, anon, authenticated;
create trigger business_search_part_link
after insert or delete or update of draft_id, receipt_part on public.business_draft_sources
for each row execute function argus_private.business_search_on_part_link();

alter table public.business_action_receipts
    drop constraint business_action_receipts_unplanned_command,
    add constraint business_action_receipts_unplanned_command check (
        turn_key is not null or ((command->>'action') = any (array[
            'review_draft'::text,
            'approve_expense'::text,
            'capture_note'::text,
            'approve_income'::text,
            'prepare_attachment'::text,
            'owner_grant'::text,
            'grant_access'::text,
            'invite_access'::text,
            'accept_invite'::text,
            'revoke_grant'::text,
            'revoke_invite'::text,
            'rebind_attachment'::text,
            'settle_remainder'::text,
            'access_seen'::text,
            'email_ai_consent_declined'::text,
            'mark_personal'::text,
            'decide_606'::text,
            'receipt_upload'::text,
            'receipt_review'::text,
            'receipt_confirm'::text,
            'approve_refund'::text,
            'set_business_rnc'::text,
            'resolve_duplicate'::text,
            'change_role'::text,
            'edit_current_note'::text,
            'append_supporting_file'::text,
            'unlink_supporting_file'::text,
            'restore_supporting_file'::text,
            'reopen_draft'::text,
            'set_business_legal_name'::text,
            'delete_document'::text,
            'restore_document'::text,
            'purge_document'::text,
            'add_part'::text, 'join_parts'::text, 'separate_parts'::text
        ])) is true
    );
alter table public.business_action_receipts
    add constraint business_receipt_parts_person_commands check (
        command->>'action' not in ('add_part','join_parts','separate_parts')
        or ((actor->>'actor_kind' = 'member' and turn_key is null and action_index is null) is true)
    );
