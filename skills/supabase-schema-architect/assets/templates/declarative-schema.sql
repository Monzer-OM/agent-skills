-- Declarative schema table template
-- Drop a copy of this into supabase/schemas/NN_<name>.sql (NN orders files so parents come first),
-- replace the placeholders, and delete the patterns you don't need. Then run:
--   supabase db diff -f create_<name>
-- to generate the migration in supabase/migrations/.
--
-- This template shows the full shape every protected table should have:
-- table → enable RLS → indexes → trigger → grant → policies. Keeping them together per file
-- means you never ship a table that's missing one of them.

create table public.<table> (
  id          uuid primary key default gen_random_uuid(),

  -- Ownership column (Pattern 1) OR tenant column (Pattern 2). Keep one, drop the other.
  user_id     uuid not null references auth.users (id) on delete cascade,
  -- org_id   uuid not null references public.organizations (id) on delete cascade,

  -- ... your columns ...
  name        text not null,
  status      text not null default 'active'
                check (status in ('active', 'archived')),

  created_at  timestamptz not null default now(),
  updated_at  timestamptz not null default now()
);

-- 1) RLS is OFF by default for SQL-created tables. Turn it on, always.
alter table public.<table> enable row level security;

-- 2) Index the RLS column(s) and any frequent filters. Missing here = sequential scans.
create index <table>_user_id_idx on public.<table> (user_id);
-- create index <table>_org_id_idx on public.<table> (org_id);

-- 3) Keep updated_at honest (requires the moddatetime extension; see updated_at_trigger.sql).
create trigger <table>_updated_at before update on public.<table>
  for each row execute procedure extensions.moddatetime (updated_at);

-- 4) Explicit grant (2026): without this the table is invisible over the Data API.
grant select, insert, update, delete on public.<table> to authenticated;

-- 5) One policy per operation, role named, functions wrapped in (select …).
--    --- Pattern 1: ownership ---
create policy "<table> select own" on public.<table> for select to authenticated
  using ( (select auth.uid()) = user_id );
create policy "<table> insert own" on public.<table> for insert to authenticated
  with check ( (select auth.uid()) = user_id );
create policy "<table> update own" on public.<table> for update to authenticated
  using ( (select auth.uid()) = user_id )
  with check ( (select auth.uid()) = user_id );
create policy "<table> delete own" on public.<table> for delete to authenticated
  using ( (select auth.uid()) = user_id );

--    --- Pattern 2: tenant isolation (swap in for Pattern 1; needs public.user_org_ids()) ---
-- create policy "<table> select org" on public.<table> for select to authenticated
--   using ( org_id in (select public.user_org_ids()) );
-- create policy "<table> insert org" on public.<table> for insert to authenticated
--   with check ( org_id in (select public.user_org_ids()) );
-- create policy "<table> update org" on public.<table> for update to authenticated
--   using ( org_id in (select public.user_org_ids()) )
--   with check ( org_id in (select public.user_org_ids()) );
-- create policy "<table> delete org" on public.<table> for delete to authenticated
--   using ( org_id in (select public.user_org_ids()) );
