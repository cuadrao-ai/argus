begin;
set local lock_timeout = '5s';

-- One row per person: the month of their first clean 606 or 607, and the
-- showings of the invite card that follows a later one.
create table argus_private.personal_invitation_cards (
    person_id uuid primary key references auth.users(id) on delete cascade,
    first_clean_month date not null check (extract(day from first_clean_month) = 1),
    shown_count smallint not null default 0 check (shown_count >= 0),
    last_shown_at timestamptz,
    closed_at timestamptz,
    check ((shown_count = 0) = (last_shown_at is null))
);
alter table argus_private.personal_invitation_cards enable row level security;
revoke all on argus_private.personal_invitation_cards
    from public, anon, authenticated, service_role;

commit;
