"""The Postgres pull: one head seek per waiting person and one fenced turn."""

_PERSON = "coalesce(d.read_person_id,d.user_id)"
_LIVE = """
    public.financial_document_extractions d
    join public.financial_source_connections c on (c.id,c.user_id)=(d.connection_id,d.user_id)
    where c.source='statement' and c.status<>'disconnected'
"""
_WAITING = """
    and (c.lease_until is null or c.lease_until<=%(now)s)
    and d.draft->>'status'='queued'
    and (d.draft->>'source_available')::boolean
    and d.preparation_job->>'dispatched_at' is null
    and (d.preparation_job->>'draft_version')::integer=(d.draft->>'version')::integer
    and coalesce((d.preparation_job->>'not_before')::timestamptz<=%(now)s,true)
"""
_HEAD = f"""
    select {_PERSON} person,
        greatest(
            coalesce((d.preparation_job->>'asked_at')::timestamptz,
                (d.draft->>'updated_at')::timestamptz),
            (d.preparation_job->>'not_before')::timestamptz
        ) waiting_since
    from {_LIVE} {_WAITING}
"""
_HEAD_ORDER = f"order by {_PERSON},d.created_at,d.connection_id limit 1"

# Lock the person before their head: Auth deletion must not block the global pull.
_TAKE = f"""
    select confirmed.id person, ready.connection_id
    from (
        select id from auth.users where id=ranked.person
        for key share skip locked
    ) confirmed
    cross join lateral (
        select d.connection_id from {_LIVE} {_WAITING}
        and {_PERSON}=confirmed.id
        order by d.created_at,d.connection_id limit 1 for update of d skip locked
    ) ready
"""

# The caller already holds the global pull lock; the statement's snapshot starts after it.
PULL = f"""
with recursive active as materialized (
    select d.connection_id,{_PERSON} person from {_LIVE}
    and d.draft->>'status' in ('queued','preparing') and c.lease_until>%(now)s
    union
    select d.connection_id,{_PERSON} person from {_LIVE}
    and d.draft->>'status'='queued' and d.preparation_job->>'dispatched_at' is not null
    and (d.preparation_job->>'dispatched_at')::timestamptz>%(fresh)s
), room as materialized (
    select count(*)<%(cap)s available from active
), heads as (
    select head.* from room cross join lateral (
        {_HEAD} and room.available {_HEAD_ORDER}
    ) head
    union all
    select head.* from heads previous cross join lateral (
        {_HEAD} and {_PERSON}>previous.person {_HEAD_ORDER}
    ) head
), ranked as materialized (
    select heads.person, row_number() over (
        order by coalesce(counts.reading,0),
            greatest(heads.waiting_since,turns.last_granted_at),heads.person
    ) place
    from heads
    left join (select person,count(*) reading from active group by person) counts using(person)
    left join argus_private.document_read_turns turns on turns.person_id=heads.person
), tries as (
    select ranked.place,taken.person,taken.connection_id
    from ranked left join lateral ({_TAKE}) taken on true
    where ranked.place=1
    union all
    select ranked.place,taken.person,taken.connection_id
    from tries previous join ranked on ranked.place=previous.place+1
    left join lateral ({_TAKE}) taken on true
    where previous.connection_id is null
), dispatched as (
    update public.financial_document_extractions pulled set preparation_job=
        pulled.preparation_job || jsonb_build_object('dispatched_at',%(now)s::timestamptz)
    from tries
    where pulled.connection_id=tries.connection_id
    returning pulled.connection_id,pulled.preparation_job->>'attempt_id' attempt_id,tries.person
), turn as (
    insert into argus_private.document_read_turns(person_id,last_granted_at)
    select person,greatest(
        %(now)s::timestamptz,
        (select max(last_granted_at) from argus_private.document_read_turns)+interval '1 microsecond'
    ) from dispatched
    on conflict(person_id) do update set last_granted_at=excluded.last_granted_at
    returning person_id
)
select dispatched.connection_id::text,dispatched.attempt_id
from dispatched join turn on turn.person_id=dispatched.person
"""
