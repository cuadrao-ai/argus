alter table public.profiles
    add column appearance_kind text not null default 'color'
        check (appearance_kind in ('photo', 'color'));

-- Keep existing photos visible after the rollout.
update public.profiles as p
set appearance_kind = 'photo'
where exists (select 1 from public.profile_photos as f where f.user_id = p.id);
