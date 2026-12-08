-- =====================================================================
-- Sketch Collector — Supabase schema
-- Run this whole file once in: Supabase Dashboard → SQL Editor → New query.
-- It is safe to re-run (it drops and recreates its own policies/trigger).
--
-- Prerequisite: Authentication → Sign In / Providers → enable
--               "Allow anonymous sign-ins".
-- =====================================================================


-- ---------------------------------------------------------------------
-- 1. drawings table (metadata; the PNGs live in the `sketches` bucket)
-- ---------------------------------------------------------------------
create table if not exists public.drawings (
  id           uuid        primary key,                 -- = drawing_id, generated in the browser
  user_id      uuid        not null references auth.users (id),  -- anonymous auth uid, forced by trigger
  artist_id    text        not null,
  class_label  text        not null,
  image_path   text        not null unique,
  app_version  text        not null,
  created_at   timestamptz not null default now(),

  constraint drawings_artist_id_format
    check (artist_id ~ '^[a-z0-9_]{2,24}$'),

  constraint drawings_class_label_valid
    check (class_label in ('key', 'cat', 't_shirt', 'crown', 'camera',
                           'guitar', 'clock', 'flower', 'envelope', 'house')),

  -- The path must be exactly {class_label}/{artist_id}_{id}.png,
  -- so a row can never point at some other file.
  constraint drawings_image_path_matches
    check (image_path = class_label || '/' || artist_id || '_' || id::text || '.png'),

  constraint drawings_app_version_format
    check (app_version ~ '^[0-9]+\.[0-9]+\.[0-9]+$')
);

create index if not exists drawings_user_class_idx on public.drawings (user_id, class_label);
create index if not exists drawings_artist_idx     on public.drawings (artist_id);


-- ---------------------------------------------------------------------
-- 2. Server-side values + per-class cap (BEFORE INSERT trigger)
--    SECURITY DEFINER so the count can see the user's earlier rows,
--    even though the user has no SELECT policy on this table.
-- ---------------------------------------------------------------------
create or replace function public.drawings_before_insert()
returns trigger
language plpgsql
security definer
set search_path = public
as $$
declare
  max_per_class constant int := 5;
  existing_count int;
begin
  -- Never trust the client for these two columns.
  new.user_id    := auth.uid();
  new.created_at := now();

  if new.user_id is null then
    raise exception 'Not signed in';
  end if;

  -- Prevent race condition: two concurrent inserts could both see 4 existing rows and allow a 5th and 6th row to be inserted.
  perform pg_advisory_xact_lock(hashtext(new.user_id::text));
  
  select count(*)
  into existing_count
  from public.drawings
  where user_id = new.user_id
    and class_label = new.class_label;

  if existing_count >= max_per_class then
    raise exception 'You have reached the maximum of % drawings for class "%".', max_per_class, new.class_label;
  end if;

  return new;
end;
$$;

drop trigger if exists drawings_before_insert on public.drawings;
create trigger drawings_before_insert
  before insert on public.drawings
  for each row execute function public.drawings_before_insert();


-- ---------------------------------------------------------------------
-- 3. Row Level Security: insert-only for signed-in (anonymous) users
-- ---------------------------------------------------------------------
alter table public.drawings enable row level security;

drop policy if exists "drawings: insert own" on public.drawings;
create policy "drawings: insert own"
  on public.drawings
  for insert
  to authenticated            -- anonymous users have the `authenticated` role
  with check (true);          -- user_id is forced by the trigger above

-- Table privileges. Newer Supabase projects don't grant these by default,
-- so the policy above does nothing without an explicit INSERT grant.
grant insert on public.drawings to authenticated;
-- The backup script (scripts/backup.py) reads with the secret key, which
-- acts as service_role. It bypasses RLS but still needs the table grant.
grant select on public.drawings to service_role;

-- Belt and braces: no SELECT/UPDATE/DELETE policies exist, but also
-- remove the table privileges so these can never be granted by accident.
revoke update, delete, truncate on public.drawings from anon, authenticated;


-- ---------------------------------------------------------------------
-- 4. Storage bucket `sketches` (private, PNG only, 200 KB max)
-- ---------------------------------------------------------------------
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('sketches', 'sketches', false, 204800, array['image/png'])
on conflict (id) do update
  set public             = excluded.public,
      file_size_limit    = excluded.file_size_limit,
      allowed_mime_types = excluded.allowed_mime_types;


-- ---------------------------------------------------------------------
-- 5. Storage policies
-- ---------------------------------------------------------------------
-- Upload: only correctly named PNGs into a valid class folder.
drop policy if exists "sketches: insert" on storage.objects;
create policy "sketches: insert"
  on storage.objects
  for insert
  to authenticated
  with check (
    bucket_id = 'sketches'
    and name ~ '^(key|cat|t_shirt|crown|camera|guitar|clock|flower|envelope|house)/[a-z0-9_]{2,24}_[0-9a-f-]{36}\.png$'
  );

-- Orphan cleanup: a user may see/delete ONLY their own file, ONLY for
-- 10 minutes after uploading it. (Storage's remove() needs SELECT + DELETE.)
drop policy if exists "sketches: select own recent" on storage.objects;
create policy "sketches: select own recent"
  on storage.objects
  for select
  to authenticated
  using (
    bucket_id = 'sketches'
    and owner_id = (select auth.uid())::text
    and created_at > now() - interval '10 minutes'
  );

drop policy if exists "sketches: delete own recent" on storage.objects;
create policy "sketches: delete own recent"
  on storage.objects
  for delete
  to authenticated
  using (
    bucket_id = 'sketches'
    and owner_id = (select auth.uid())::text
    and created_at > now() - interval '10 minutes'
  );


-- =====================================================================
-- 6. FREEZE (run later, once collection is finished and backed up)
-- =====================================================================
-- drop policy if exists "drawings: insert own"         on public.drawings;
-- drop policy if exists "sketches: insert"             on storage.objects;
-- drop policy if exists "sketches: select own recent"  on storage.objects;
-- drop policy if exists "sketches: delete own recent"  on storage.objects;
