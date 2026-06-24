-- Helper functions for RLS
-- These are `security definer` + `stable` so they (a) bypass the membership/role tables' own RLS
-- to avoid recursion, and (b) get evaluated once per statement (an initPlan) when called as
-- `(select helper())` in a policy, instead of once per row.
--
-- `set search_path = ''` is a hardening guard: it stops a malicious search_path from redirecting
-- the function's table references, so every name inside MUST be fully schema-qualified.
--
-- Adjust table/column names to your schema. Assumes Supabase Auth (auth.uid()).

-- The set of org_ids the current user belongs to. Used by tenant-isolation policies as:
--   using ( org_id in (select public.user_org_ids()) )
create or replace function public.user_org_ids()
returns setof uuid
language sql
security definer
stable
set search_path = ''
as $$
  select org_id
  from public.memberships
  where user_id = (select auth.uid());
$$;

-- Whether the current user holds a global role. Used as:
--   using ( (select public.has_role('admin')) or (select auth.uid()) = user_id )
create or replace function public.has_role(target_role text)
returns boolean
language sql
security definer
stable
set search_path = ''
as $$
  select exists (
    select 1
    from public.user_roles
    where user_id = (select auth.uid())
      and role = target_role
  );
$$;

-- Whether the current user holds a role WITHIN a specific org (per-tenant RBAC). Used as:
--   using ( (select public.has_org_role(org_id, 'admin')) )
create or replace function public.has_org_role(target_org uuid, target_role text)
returns boolean
language sql
security definer
stable
set search_path = ''
as $$
  select exists (
    select 1
    from public.memberships
    where user_id = (select auth.uid())
      and org_id = target_org
      and role = target_role
  );
$$;

-- Lock these helpers down: they should be callable by app roles (so policies can use them) but
-- their definitions live server-side. They cannot be used to escalate because they only ever read
-- the *current* user's memberships/roles.
grant execute on function public.user_org_ids()              to authenticated;
grant execute on function public.has_role(text)              to authenticated;
grant execute on function public.has_org_role(uuid, text)    to authenticated;
