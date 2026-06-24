-- updated_at trigger
-- Keeps updated_at honest on every UPDATE without trusting the client.
-- Supabase ships the `moddatetime` extension for exactly this — prefer it over a hand-rolled
-- function. Enable it once per project, then add one trigger per table.

create extension if not exists moddatetime schema extensions;

-- Per table (the column must already exist as `updated_at timestamptz not null default now()`):
create trigger <table>_updated_at
  before update on public.<table>
  for each row
  execute procedure extensions.moddatetime (updated_at);

-- ---------------------------------------------------------------------------------------------
-- Plain-Postgres alternative (no extension), if you'd rather own the function:
--
-- create or replace function public.set_updated_at()
-- returns trigger
-- language plpgsql
-- as $$
-- begin
--   new.updated_at = now();
--   return new;
-- end;
-- $$;
--
-- create trigger <table>_updated_at
--   before update on public.<table>
--   for each row execute procedure public.set_updated_at();
