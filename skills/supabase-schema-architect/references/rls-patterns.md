# RLS Patterns

Row Level Security is the heart of a Supabase schema. This file is the reference for designing
policies that are correct *and* fast. Read the pattern that matches the app's access model,
copy it, and adapt the table/column names.

## Contents
1. Mental model
2. Policy anatomy
3. Pattern 1 — Ownership (a row belongs to one user)
4. Pattern 2 — Team / organization membership
5. Pattern 3 — Role-based access control (RBAC)
6. Pattern 4 — Public read, authenticated write
7. Performance rules
8. Footguns
9. Testing RLS

---

## 1. Mental model

A policy is a boolean SQL expression the database silently `AND`s into every query against the
table, per row. `USING` filters which existing rows are visible/affected; `WITH CHECK` validates
rows being written. If the expression is true for a row, the row exists for that request; if
false, the row simply doesn't exist as far as that request is concerned — no error, just absence.

This is *defense in depth*: it holds for the REST API, GraphQL, Realtime, and direct connections
alike, so a missing `WHERE` clause in application code can't leak data. It also means the
database — not your app — is the source of truth for authorization.

## 2. Policy anatomy

Write one policy per operation. Combining them hides bugs and the clauses differ per operation.

```sql
-- SELECT and DELETE use USING (which rows can I see / remove?)
create policy "select own"  on public.notes for select to authenticated
  using ( (select auth.uid()) = user_id );

-- INSERT uses WITH CHECK (is the row I'm creating allowed?)
create policy "insert own"  on public.notes for insert to authenticated
  with check ( (select auth.uid()) = user_id );

-- UPDATE needs BOTH: USING (which rows may I target) + WITH CHECK (what may I change them to)
create policy "update own"  on public.notes for update to authenticated
  using ( (select auth.uid()) = user_id )
  with check ( (select auth.uid()) = user_id );

create policy "delete own"  on public.notes for delete to authenticated
  using ( (select auth.uid()) = user_id );
```

Three things in there are deliberate and easy to forget:
- **`to authenticated`** names the Postgres role the policy applies to. Without it the policy is
  also evaluated for the `anon` role, which is both a small security smell and a performance cost
  (the planner can short-circuit anon requests when the role is named).
- **`(select auth.uid())`** is wrapped in a subquery on purpose — see §7.
- **`update` requires a working `select` policy too.** An update with no matching select policy
  silently affects zero rows.

`auth.uid()` returns `null` for unauthenticated requests, so `(select auth.uid()) = user_id`
naturally excludes anon. When you *want* to allow anon and rely on a different condition, check
auth explicitly rather than leaning on a null comparison.

## 3. Pattern 1 — Ownership

The simplest and most common case: each row has a `user_id` and belongs to exactly one user.

```sql
create table public.notes (
  id          uuid primary key default gen_random_uuid(),
  user_id     uuid not null references auth.users (id) on delete cascade,
  title       text not null,
  body        text,
  created_at  timestamptz not null default now(),
  updated_at  timestamptz not null default now()
);

alter table public.notes enable row level security;

-- Index the RLS column. Without this, the policy forces a sequential scan.
create index notes_user_id_idx on public.notes (user_id);

-- Explicit grant (required as of 2026 — RLS controls rows, the grant controls table access).
grant select, insert, update, delete on public.notes to authenticated;

create policy "Users select own notes" on public.notes for select to authenticated
  using ( (select auth.uid()) = user_id );
create policy "Users insert own notes" on public.notes for insert to authenticated
  with check ( (select auth.uid()) = user_id );
create policy "Users update own notes" on public.notes for update to authenticated
  using ( (select auth.uid()) = user_id )
  with check ( (select auth.uid()) = user_id );
create policy "Users delete own notes" on public.notes for delete to authenticated
  using ( (select auth.uid()) = user_id );
```

Set the `user_id` server-side or default it to `auth.uid()`; never trust the client to send the
correct owner — the `with check` on insert is what enforces that they can't.

## 4. Pattern 2 — Team / organization membership

Multi-tenant apps share rows across a team/org. A user can access a row if they're a member of
the org that owns it. The naive way to express this is correct but **slow**, because it runs a
join (and the join table's own RLS) for every row. The fast way pushes the membership lookup
into a `security definer` `stable` function that the planner can cache.

```sql
-- Membership join table.
create table public.memberships (
  user_id  uuid not null references auth.users (id) on delete cascade,
  org_id   uuid not null references public.organizations (id) on delete cascade,
  role     text not null default 'member',
  primary key (user_id, org_id)
);
create index memberships_user_id_idx on public.memberships (user_id);
create index memberships_org_id_idx  on public.memberships (org_id);

-- Helper: the set of org_ids the current user belongs to. SECURITY DEFINER lets it bypass the
-- memberships table's own RLS (avoiding recursion and a second policy evaluation); STABLE lets
-- the planner cache the result for the whole statement; the empty search_path is a hardening
-- guard, so every reference inside must be schema-qualified. (Full version in
-- assets/snippets/helper_functions.sql.)
create or replace function public.user_org_ids()
returns setof uuid
language sql
security definer
stable
set search_path = ''
as $$
  select org_id from public.memberships where user_id = (select auth.uid());
$$;

-- A tenant table. Note tenant rows are matched with `org_id in (select user_org_ids())`,
-- NOT with a join — this is the key performance move.
create table public.projects (
  id          uuid primary key default gen_random_uuid(),
  org_id      uuid not null references public.organizations (id) on delete cascade,
  name        text not null,
  created_at  timestamptz not null default now()
);
alter table public.projects enable row level security;
create index projects_org_id_idx on public.projects (org_id);
grant select, insert, update, delete on public.projects to authenticated;

create policy "Members read org projects" on public.projects for select to authenticated
  using ( org_id in (select public.user_org_ids()) );
create policy "Members create org projects" on public.projects for insert to authenticated
  with check ( org_id in (select public.user_org_ids()) );
create policy "Members update org projects" on public.projects for update to authenticated
  using ( org_id in (select public.user_org_ids()) )
  with check ( org_id in (select public.user_org_ids()) );
create policy "Members delete org projects" on public.projects for delete to authenticated
  using ( org_id in (select public.user_org_ids()) );
```

Why `org_id in (select user_org_ids())` beats the equivalent join: Supabase's own testing shows
that filtering a row column against a precomputed set is dramatically faster than a correlated
subquery that joins back to the membership table for each row. The shape
`tenant_col in (select … where user_id = auth.uid())` is the one to reach for.

## 5. Pattern 3 — Role-based access control (RBAC)

Two solid approaches. Pick based on how often roles are read vs. how often they change.

### 5a. Roles in a table + `security definer` check (flexible, changes take effect immediately)

```sql
create table public.user_roles (
  user_id uuid not null references auth.users (id) on delete cascade,
  role    text not null,            -- e.g. 'admin', 'moderator'
  primary key (user_id, role)
);

create or replace function public.has_role(target_role text)
returns boolean
language sql
security definer
stable
set search_path = ''
as $$
  select exists (
    select 1 from public.user_roles
    where user_id = (select auth.uid()) and role = target_role
  );
$$;

-- Usage: admins see every row; everyone else sees their own.
create policy "Admins or owners read" on public.documents for select to authenticated
  using ( (select public.has_role('admin')) or (select auth.uid()) = user_id );
```

Wrap the function call in `(select …)` so it's evaluated once per statement, not once per row.

### 5b. Role as a JWT custom claim (fastest reads, no per-request table lookup)

For read-heavy apps, baking the role into the JWT via a **Custom Access Token Auth Hook** removes
the database lookup entirely — the policy reads the claim straight off the token. The tradeoff is
that a role change only takes effect when the token is refreshed. Hook definition is in
`assets/snippets/custom_access_token_hook.sql`; once installed, policies read it like:

```sql
create policy "Admins read all" on public.documents for select to authenticated
  using ( (select auth.jwt() ->> 'user_role') = 'admin' or (select auth.uid()) = user_id );
```

Never trust a role claim the client could set — only the auth hook (running as
`supabase_auth_admin`) may write it, and the hook function must be revoked from `authenticated`,
`anon`, and `public`.

## 6. Pattern 4 — Public read, authenticated write

Content visible to everyone but only editable by its author (blog posts, public profiles).

```sql
alter table public.posts enable row level security;
grant select on public.posts to anon, authenticated;
grant insert, update, delete on public.posts to authenticated;

create policy "Anyone reads published posts" on public.posts for select to anon, authenticated
  using ( published = true or (select auth.uid()) = author_id );
create policy "Authors write own posts" on public.posts for insert to authenticated
  with check ( (select auth.uid()) = author_id );
create policy "Authors update own posts" on public.posts for update to authenticated
  using ( (select auth.uid()) = author_id )
  with check ( (select auth.uid()) = author_id );
```

## 7. Performance rules

RLS runs on every row a query touches (including `limit`/`offset` queries, which still scan to
order). On large tables its cost dominates, so design for it:

1. **Wrap functions in a subquery.** `(select auth.uid())`, `(select auth.jwt())`,
   `(select public.has_role('admin'))`. This triggers an initPlan that evaluates the function
   once per statement rather than once per row — Supabase reports 100×+ gains on large tables.
   Only valid when the result doesn't depend on the row's own data (which is true for all of the
   above).
2. **Index every column the policy filters on.** `user_id`, `tenant_id`/`org_id`, and the
   membership join keys. Reported improvements are 100×+ on large tables; missing indexes are the
   number-one cause of slow RLS.
3. **Name the role with `to authenticated` / `to anon`.** Execution stops early for roles the
   policy doesn't target.
4. **Avoid joins inside policies.** Replace a correlated join with `col in (select … )` over a
   `security definer` helper (§4). Joining also drags in the joined table's RLS unless the helper
   bypasses it.
5. **Rewrite membership checks toward the row column.**
   `team_id in (select team_id from team_user where user_id = (select auth.uid()))`
   beats `(select auth.uid()) in (select user_id from team_user where team_id = table.team_id)`.
6. **Add a matching client-side filter.** Even though RLS enforces it, calling
   `.eq('user_id', userId)` from the client helps the planner pick the index.
7. **Measure with `EXPLAIN ANALYZE`** (or PostgREST's `.explain()`), comparing the same query with
   RLS on vs. off in a non-production database. If both are slow, the query — not the policy — is
   the problem.

## 8. Footguns

- **RLS off by default in SQL.** Tables made via the SQL editor or a migration have RLS
  *disabled*; the dashboard Table Editor enables it but raw SQL does not. Always add the
  `enable row level security` line.
- **RLS on, no policy → empty results.** Looks like a broken app with no error. Every protected
  table needs its policies.
- **`using (true)`** exposes every row to every targeted role. Only acceptable for genuinely
  public data, and worth a comment saying so explicitly.
- **`service_role` in a policy.** It bypasses RLS entirely and is server-only; referencing it in
  a policy is a category error.
- **Views bypass RLS.** Postgres creates views as `security definer`, so they ignore the
  underlying tables' policies. On PG15+ set `with (security_invoker = true)` so the view honors
  the caller's policies.
- **Leaky functions.** Functions used in policies can be called directly through the API. If a
  `security definer` function would expose sensitive data when called on its own, put it in a
  private (non-exposed) schema.
- **Don't lean on `auth.uid()`/`auth.jwt()` alone to exclude anon.** Use the `to` role clause;
  a null comparison is not an access-control boundary.
- **Forgetting grants (2026).** Even a perfect policy returns nothing if the role was never
  granted table access. RLS narrows; the grant admits.

## 9. Testing RLS

- **The SQL editor bypasses RLS** (it runs as a privileged role). Testing there proves nothing
  about what a real user sees. Test from the client SDK with a real user session, or impersonate
  the role in SQL.
- Locally, use the Supabase CLI: create test users, sign them in, and assert each sees exactly the
  rows they should — including the negative cases (user A must *not* see user B's rows).
- For repeatable checks, write **pgTAP** tests that set the role/claims and assert row visibility;
  run them in CI so a future migration can't silently widen access.
- Quick manual check: in psql, `set role authenticated;` and
  `set request.jwt.claims = '{"sub":"<user-uuid>"}';` then run the query and confirm the row set.
