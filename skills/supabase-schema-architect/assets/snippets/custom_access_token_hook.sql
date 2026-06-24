-- Custom Access Token Auth Hook — JWT-based RBAC
-- Bakes the user's role into the access token as a `user_role` claim, so RLS policies read it
-- straight off the JWT with zero per-request table lookups:
--   using ( (select auth.jwt() ->> 'user_role') = 'admin' )
--
-- Tradeoff vs. a roles table: fastest reads, but a role change only takes effect when the token
-- is refreshed. Good for read-heavy apps with stable roles.
--
-- After creating this function, enable it in the dashboard under
-- Authentication > Hooks > Custom Access Token, OR set it in config.toml for local dev:
--   [auth.hook.custom_access_token]
--   enabled = true
--   uri = "pg-functions://postgres/public/custom_access_token_hook"

-- Source of truth for roles.
create table if not exists public.user_roles (
  user_id uuid not null references auth.users (id) on delete cascade,
  role    text not null,
  primary key (user_id, role)
);
alter table public.user_roles enable row level security;
create index if not exists user_roles_user_id_idx on public.user_roles (user_id);
-- No client policy granting writes: roles are managed server-side / by admins only.

create or replace function public.custom_access_token_hook(event jsonb)
returns jsonb
language plpgsql
stable
as $$
declare
  claims    jsonb;
  found_role text;
begin
  select role into found_role
  from public.user_roles
  where user_id = (event->>'user_id')::uuid
  limit 1;

  claims := event->'claims';

  if found_role is not null then
    claims := jsonb_set(claims, '{user_role}', to_jsonb(found_role));
  else
    claims := jsonb_set(claims, '{user_role}', 'null');
  end if;

  event := jsonb_set(event, '{claims}', claims);
  return event;
end;
$$;

-- Only the auth admin may run the hook. Crucially, revoke it from app roles so a client can never
-- invoke it or otherwise influence its own claim.
grant usage   on schema public to supabase_auth_admin;
grant execute on function public.custom_access_token_hook to supabase_auth_admin;
revoke execute on function public.custom_access_token_hook from authenticated, anon, public;

-- The hook reads user_roles, so the auth admin needs to see it.
grant select on public.user_roles to supabase_auth_admin;
create policy "Auth admin reads roles" on public.user_roles
  as permissive for select to supabase_auth_admin using (true);
