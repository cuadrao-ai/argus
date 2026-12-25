-- A purge and a custody move refresh search once for the whole Business, so the
-- locks they hold do not grow with its records. Every other write refreshes its
-- own record, as before.

begin;

set local lock_timeout = '5s';

-- Make one record's row equal to its projection: written, changed or removed.
-- A failure here never refuses the write that fired it; the row stays as it
-- was and the rebuild script repairs it.
create or replace function argus_private.business_search_refresh(p_kind text, p_record uuid)
returns void language plpgsql security definer set search_path = '' as $$
begin
    -- A whole-Business job refreshes no single record: a purge takes the rows
    -- with the Business, and a custody move refreshes them all when it ends.
    if p_record is null
        or coalesce(current_setting('argus.business_purge_space', true), '') <> ''
        or coalesce(current_setting('argus.business_custody_space', true), '') <> ''
    then
        return;
    end if;
    begin
        -- Two writers of one record take turns: the second reads the projection
        -- only after the first has committed, so it never writes back old facts.
        perform pg_advisory_xact_lock(
            hashtextextended('business_search:' || p_kind || ':' || p_record::text, 0)
        );
        with fresh as (
            select * from argus_private.business_search_projection
            where kind = p_kind and record_id = p_record
        ), gone as (
            delete from public.business_search_index i
            where i.kind = p_kind and i.record_id = p_record
                and not exists (select 1 from fresh)
        )
        insert into public.business_search_index as i
        select * from fresh
        on conflict (kind, record_id) do update set
            space_id = excluded.space_id,
            draft_id = excluded.draft_id,
            receipt_id = excluded.receipt_id,
            expense_id = excluded.expense_id,
            amount = excluded.amount,
            amount_minor = excluded.amount_minor,
            currency = excluded.currency,
            occurred_on = excluded.occurred_on,
            rnc = excluded.rnc,
            ncf = excluded.ncf,
            ecf = excluded.ecf,
            fiscal_digits = excluded.fiscal_digits,
            folded = excluded.folded,
            note = excluded.note,
            note_folded = excluded.note_folded,
            sender = excluded.sender,
            received_at = excluded.received_at
        where (i.*) is distinct from (excluded.*);
    exception when others then
        if sqlstate like '40%' then
            raise;
        end if;
        raise warning 'business_search_refresh % % failed: %', p_kind, p_record, sqlstate;
    end;
end;
$$;

-- The one refresh of a custody move, after its last row has moved. It covers
-- every record the Business has, and every row search still holds for it. A
-- custodian holds one Business, so the activities under its name are all of them.
create function argus_private.business_search_on_custody_move() returns trigger
language plpgsql security definer set search_path = '' as $$
declare
    columns text;
    v_kind text;
    records uuid[];
begin
    -- A writer that already holds one of these rows commits first, and the
    -- projection is read after it.
    perform 1 from public.business_search_index where space_id = new.space_id for update;
    select string_agg(format('%1$I = excluded.%1$I', attname), ', ') into strict columns
    from pg_attribute
    where attrelid = 'public.business_search_index'::regclass and attnum > 0 and not attisdropped;
    for v_kind, records in
        select kind, array_agg(record_id)
        from (
            select kind, record_id from public.business_search_index
            where space_id = new.space_id
            union
            select 'documents', id from public.financial_source_connections
            where owner_space_id = new.space_id
            union
            select 'documents', child_draft_id from public.business_receipt_documents
            where space_id = new.space_id
            union
            select 'accounts', id from public.financial_accounts
            where owner_space_id = new.space_id
            union
            select k.kind, m.activity_id
            from public.financial_activity_memberships m
            cross join (values ('expenses'), ('ventas')) k(kind)
            where m.user_id = new.custodian_id
        ) known
        group by kind
    loop
        execute format($sql$
            with fresh as (
                select * from argus_private.business_search_projection
                where kind = $1 and record_id = any($2)
            ), gone as (
                delete from public.business_search_index i
                where i.kind = $1 and i.record_id = any($2)
                    and not exists (select 1 from fresh f where f.record_id = i.record_id)
            )
            insert into public.business_search_index as i
            select * from fresh
            on conflict (kind, record_id) do update set %s
            where (i.*) is distinct from (excluded.*)
        $sql$, columns) using v_kind, records;
    end loop;
    return null;
exception when others then
    -- The move is tried again after a lock it could not get.
    if sqlstate like '40%' or sqlstate like '55%' then
        raise;
    end if;
    raise warning 'business_search_on_custody_move % failed: %', new.space_id, sqlstate;
    return null;
end;
$$;
revoke all on function argus_private.business_search_on_custody_move()
from public, anon, authenticated;

create trigger business_search_custody_move
after update of moved_at on argus_private.business_custody_reservations
for each row when (old.moved_at is null and new.moved_at is not null)
execute function argus_private.business_search_on_custody_move();

-- Nothing calls these through the data API. A trigger fires its function without
-- asking for the writer's EXECUTE.
revoke execute on function
    public.argus_search_symbol_casefold(text),
    public.set_updated_at()
from public, anon, authenticated;

-- An account deletion finds the rows that name the person by these columns.
create index financial_record_revisions_recorded_by_idx
on public.financial_record_revisions (recorded_by) where recorded_by is not null;
create index financial_record_revisions_reversal_owner_idx
on public.financial_record_revisions (reversal_of_owner_id) where reversal_of_owner_id is not null;
create index business_receipt_read_states_person_idx
on public.business_receipt_read_states (person_id);

commit;
