begin;

set local lock_timeout = '5s';
set local statement_timeout = '60s';

-- These are the existing feed sources and visibility predicates. No event is
-- copied and no grants or policies change. The API's opaque id still breaks
-- timestamp ties; the timestamp prefix lets reads seek to a cursor or day.
create index business_action_receipts_feed_idx
    on public.business_action_receipts (space_id, created_at desc)
    where outcome->>'outcome' = 'applied';
create index business_action_receipts_feed_action_idx
    on public.business_action_receipts (space_id, (command->>'action'), created_at desc)
    where outcome->>'outcome' = 'applied';
create index business_ownership_transfers_feed_idx
    on public.business_ownership_transfers (space_id, resolved_at desc)
    where status = 'accepted';
create index business_receipt_reading_consents_feed_idx
    on public.business_receipt_reading_consents (space_id, consented_at desc);
create index business_document_purges_feed_idx
    on argus_private.business_document_purges (space_id, purged_at desc)
    where reason = 'expiry';
-- This function owns keys for both the feed and its expression index.
-- UUIDs and separators are ASCII with no escapes: the bytea cast gives the
-- same bytes as the historical convert_to(..., 'UTF8') and is immutable.
create function public.business_activity_actor_key(
    p_space_id uuid, p_actor_kind text, p_actor_id uuid
) returns text
language sql
immutable
parallel safe
as $$
    select case when p_actor_kind = 'extractor'
        then left(encode(sha256((p_space_id::text || ':extractor')::bytea), 'hex'), 32)
        else left(encode(sha256((p_space_id::text || ':actor:' || p_actor_id::text)::bytea), 'hex'), 32)
    end
$$;

revoke execute on function public.business_activity_actor_key(uuid, text, uuid)
    from public, anon, authenticated;
grant execute on function public.business_activity_actor_key(uuid, text, uuid)
    to service_role;

create index business_action_receipts_feed_actor_idx
    on public.business_action_receipts (
        space_id,
        public.business_activity_actor_key(space_id, actor->>'actor_kind', actor_id),
        created_at desc
    )
    where outcome->>'outcome' = 'applied';

commit;
