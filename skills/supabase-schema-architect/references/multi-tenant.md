# Multi-Tenant Isolation

When several organizations / teams / workspaces share one Supabase project, the schema's first
job is to guarantee that no tenant can ever see another tenant's data. Read this alongside
`rls-patterns.md` §4 (the team/org pattern), which has the concrete SQL.

## Choosing an isolation model

| Model | How | Use when | Cost |
|---|---|---|---|
| **Shared schema + `tenant_id` + RLS** | One set of tables; every row carries a `tenant_id` (or `org_id`); RLS scopes by membership | Almost all SaaS apps | Lowest ops cost; isolation depends entirely on correct RLS |
| **Schema-per-tenant** | A Postgres schema per tenant, same tables in each | Strong isolation needs, modest tenant count (tens–hundreds), per-tenant customization | More migration and connection complexity |
| **Database/project-per-tenant** | Separate database or Supabase project per tenant | Strict compliance, very large tenants, noisy-neighbor isolation | Highest ops cost; cross-tenant analytics is hard |

Default to **shared schema + `tenant_id` + RLS** unless a real compliance or scale requirement
pushes you up the table. It's the model Supabase is built for, and the rest of this file assumes it.

## The shared-schema pattern

Three rules make tenant isolation hold:

**1. Every tenant-scoped table carries the tenant key, and it's `not null`.**
Pick one name and use it everywhere (`org_id` or `tenant_id` — be consistent). A nullable tenant
key is a latent cross-tenant leak, because `null` slips past equality checks.

```sql
create table public.organizations (
  id          uuid primary key default gen_random_uuid(),
  name        text not null,
  created_at  timestamptz not null default now()
);

create table public.memberships (
  user_id  uuid not null references auth.users (id) on delete cascade,
  org_id   uuid not null references public.organizations (id) on delete cascade,
  role     text not null default 'member',          -- drives RBAC within the tenant
  primary key (user_id, org_id)
);
create index memberships_user_id_idx on public.memberships (user_id);
create index memberships_org_id_idx  on public.memberships (org_id);
```

**2. Membership is resolved once, through a `security definer` helper.**
Every tenant table's RLS reuses `public.user_org_ids()` (defined in
`assets/snippets/helper_functions.sql`). Centralizing it means the membership logic exists in one
place, runs fast (cached per statement), and bypasses the `memberships` table's own RLS so there's
no recursion.

```sql
create policy "tenant isolation (select)" on public.invoices for select to authenticated
  using ( org_id in (select public.user_org_ids()) );
-- …insert / update / delete policies follow the same shape (see rls-patterns.md §4)
```

**3. The tenant key is indexed, and composite-indexed with common filters.**
Because *every* query is implicitly `where org_id in (…)`, the tenant key belongs in an index,
and usually at the front of composite indexes for the table's common queries:

```sql
create index invoices_org_id_idx          on public.invoices (org_id);
create index invoices_org_status_idx      on public.invoices (org_id, status);   -- list by status
create index invoices_org_created_at_idx  on public.invoices (org_id, created_at desc);
```

## Roles within a tenant

Tenant membership and role usually travel together: a user is a `member`, `admin`, or `owner`
*of a specific org*. Store that on `memberships.role` and check it with a helper that's scoped to
the org, so "admin of org A" can't act as admin of org B. Combine with `rls-patterns.md` §5.

```sql
create or replace function public.has_org_role(target_org uuid, target_role text)
returns boolean
language sql security definer stable set search_path = ''
as $$
  select exists (
    select 1 from public.memberships
    where user_id = (select auth.uid()) and org_id = target_org and role = target_role
  );
$$;

-- Only org admins may delete projects in that org.
create policy "Org admins delete projects" on public.projects for delete to authenticated
  using ( (select public.has_org_role(org_id, 'admin')) );
```

## Gotchas specific to multi-tenancy

- **A new table without a tenant key is a leak waiting to happen.** Make "does this table need
  `org_id`?" a required question for every table you add. The linter flags tables that have RLS
  but no recognizable tenant/owner column.
- **Cross-tenant leaks through joins and foreign keys.** If table B references table A, a user who
  can read B might infer or reach A rows. Make sure both ends carry and enforce the tenant key;
  don't rely on the relationship alone.
- **Realtime respects RLS — but only your `select` policy.** A too-broad select policy leaks rows
  over Realtime subscriptions too. Keep select policies as tight as the other operations.
- **`security definer` helpers must pin `search_path = ''`** and schema-qualify every name, or a
  malicious search_path can redirect them. The snippets already do this.
- **Seed/admin scripts use `service_role` and bypass RLS** — that's fine server-side, but it means
  your tenant isolation is never exercised by those scripts. Test isolation through a normal user
  session, not the service role.
