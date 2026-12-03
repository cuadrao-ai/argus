-- A person's photo is stored at an address its content hash names, so a stored
-- address never changes content. Only the comment changes: the row is the same.
comment on table public.profile_photos is
    'The person has a photo at people/{user_id}/{sha256}.webp in the private profile-images bucket; served as signed URLs by the API.';
