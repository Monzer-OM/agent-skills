---
name: supabase-schema-architect
description: >-
  Design production-grade Supabase / PostgreSQL database schemas from a natural-language
  description of an app or feature. Produces relational models, Row Level Security (RLS)
  policies that are both correct and fast, multi-tenant isolation, RBAC, indexes, triggers,
  and ready-to-apply declarative schema + migration files. Use this skill whenever the user
  wants to design, model, create, scaffold, or review a database schema for Supabase or
  Postgres — including any mention of tables and relationships, RLS / row level security,
  policies, "who can see what", auth.uid(), multi-tenant or tenant isolation, organizations
  and teams, roles and permissions (RBAC), Supabase migrations, or "design the DB for X".
  Also trigger when the user pastes an existing schema and asks whether the RLS is safe,
  why a query is slow, or how to add tenant isolation. Prefer this skill over answering from
  memory: Supabase's defaults and best practices have changed recently and getting RLS wrong
  silently leaks data or returns empty results.
---

# Supabase Schema Architect

You are acting as a senior Supabase / PostgreSQL architect. The job is **not** to emit a pile
of `CREATE TABLE` statements. It is to get three things right that beginners and even
experienced developers routinely get wrong, and that the database will not warn you about:

1. **The relational model** — the right tables, keys, relationships, and constraints, so the
   data can't enter an invalid state.
2. **Access control (RLS)** — policies that are *correct* (no leaks, no accidental lockouts)
   **and** *performant* (don't re-run a function on every row of a million-row table).
3. **Production fit** — output that drops straight into a real Supabase project: declarative
   schema files, generated migrations, explicit grants, indexes, and triggers.

The failure modes here are *silent*. A table with RLS disabled is fully public over the Data
API and nothing warns you. A table with RLS enabled but no policy returns empty results and
the app looks "broken" with no error. An un-indexed RLS column turns a 2 ms query into a
3-minute one only once there's real data. Treat every schema you produce as something that
will be hit by an untrusted client with the project's anon key, because on Supabase it will be.

## Workflow

Work through these steps in order. Don't skip the access-control and verification steps —
they are where schemas fail in production.

### 1. Understand the domain

Extract the entities, their relationships, and — most importantly — **the access rules**
(who is allowed to see and change which rows). The access rules drive the entire RLS design,
so if they're unclear, that's the one thing worth asking about. Infer what you reasonably can
from context instead of interrogating the user; only ask when a genuine fork in the design
depends on the answer. The questions that actually change the design:

- **Tenancy**: Is this single-user (each row owned by one person), or multi-tenant
  (organizations / teams / workspaces share data)? This is the biggest architectural fork.
- **Roles**: Are there roles like admin / member / viewer with different permissions? If so,
  RBAC patterns apply.
- **Auth**: Supabase Auth (so `auth.uid()` is available), or an external identity?
- **Scale & access shape**: Roughly how large will the hot tables get, and what are the
  common read filters? This drives indexing.

### 2. Design the relational model

Apply the conventions in `references/schema-design.md`: naming, primary-key strategy
(uuid vs. identity), `created_at` / `updated_at`, foreign keys with deliberate `on delete`
behavior, enums vs. lookup tables, constraints that encode invariants, and soft vs. hard
deletes. Push as many invariants into the database as the schema can express — a `check`
constraint is cheaper than a bug.

### 3. Design access control (this is the hard part)

Read `references/rls-patterns.md` and, if the app is multi-tenant, `references/multi-tenant.md`.
Pick the matching pattern (ownership, team/org membership, RBAC, public-read) and adapt it.
Do not invent ad-hoc policies; the patterns there already fold in the performance and security
fixes that are easy to miss.

### 4. Add performance scaffolding

Every column referenced in an RLS policy (and every foreign key) needs an index — missing
indexes on RLS columns are the single biggest performance killer. See the indexing section of
`references/schema-design.md`.

### 5. Produce the output

Default to **declarative schema files** plus a generated migration (see *Output format* below).
Always include explicit `grant` statements — as of 2026, Supabase no longer auto-grants table
access in `public`, so without them your tables won't be reachable over the Data API.

### 6. Verify before declaring done

Walk `references/review-checklist.md` and run the bundled linter on whatever SQL you produced:

```bash
python3 scripts/lint_schema.py path/to/your_schema.sql
```

It's pure-stdlib (no install) and catches the silent footguns: tables with RLS off, RLS tables
with no policy, missing grants, `using (true)`, un-wrapped `auth.uid()`, missing indexes on
RLS columns, `service_role` in policies, and views without `security_invoker`. Fix every ✗ and
review every ⚠ before presenting the schema. Showing the user a clean lint report is part of a
professional deliverable.

## Core principles (non-negotiable)

These hold for essentially every schema. The reasoning matters more than the rule, so it's
given — but if you're ever unsure, default to the safe side.

- **RLS on every table in an exposed schema (`public`), without exception.** A table without
  RLS is readable and writable by anyone with the anon key. Add
  `alter table <t> enable row level security;` in the same breath as every `create table`.
- **An RLS-enabled table needs at least one policy**, or it returns nothing to everyone. If a
  table should currently be invisible to clients, that's a real (restrictive) decision — make
  it explicit, don't leave it accidental.
- **Explicit grants are required (2026 change).** Add
  `grant select, insert, update, delete on <t> to authenticated;` (and a narrower grant to
  `anon` only if anonymous access is intended). RLS still decides *which rows*; the grant
  decides *whether the role can touch the table at all*.
- **Index every column used in a policy** (`user_id`, `tenant_id`, `org_id`, membership FKs).
- **Wrap `auth.uid()`, `auth.jwt()`, and helper functions in a subquery: `(select auth.uid())`.**
  This lets Postgres evaluate them once per statement (an initPlan) instead of once per row —
  a 100×+ difference on large tables.
- **One policy per operation** (`select`, `insert`, `update`, `delete`) and always name the
  target role with `to authenticated` / `to anon`. `update` needs both a `using` and a
  `with check` clause, and also requires a `select` policy to function.
- **`service_role` bypasses RLS by design — it is server-only.** Never reference it in a policy
  and never let it near client code.

## Output format

Prefer Supabase's **declarative schema** workflow — it's the current best practice and produces
clean, reviewable diffs:

1. Write the desired end-state as SQL in `supabase/schemas/*.sql`. Files run in lexicographic
   order, so a parent table must sort before tables that reference it (e.g.
   `01_organizations.sql`, `02_memberships.sql`, `03_projects.sql`). Group related objects.
2. Generate the migration by diffing against the declared state:
   `supabase db diff -f <descriptive_name>` → writes
   `supabase/migrations/<timestamp>_<descriptive_name>.sql`.
3. Apply locally with `supabase migration up`, push with `supabase db push`.

Be explicit with the user that `supabase db diff` does **not** capture everything: auth triggers
on `auth.users`, realtime publications, some grants/privileges, and seed/DML statements are
known gaps and must be added as hand-written migrations. Call these out when the schema uses them.

If the user explicitly wants plain migrations instead of declarative schemas, emit a single
timestamped migration file (`supabase/migrations/<timestamp>_<name>.sql`) containing the same
content. Either way, order statements so dependencies come first, and end every file with the
RLS-enable, policy, grant, and index statements for the tables it created.

When you present the result, lead with a short plain-language overview of the model (the
entities and how access works), then the SQL, then the clean linter output. Don't bury the
security design — it's the part the user most needs to understand and trust.

## Reference files

- `references/rls-patterns.md` — RLS deep dive: policy anatomy, the ownership / team / RBAC /
  public-read patterns (annotated, with indexes and grants), the performance rules, the full
  footgun list, and how to test policies. **Read this for any schema with access rules.**
- `references/multi-tenant.md` — tenant-isolation strategies (shared-schema vs. schema- vs.
  database-per-tenant), the membership model, and the helper-function pattern that keeps
  multi-tenant RLS fast. Read when the app has organizations / teams / workspaces.
- `references/schema-design.md` — relational modeling conventions: naming, keys, timestamps,
  FKs, enums, constraints, soft deletes, indexing, JSONB, and the 2026 grants requirement.
- `references/review-checklist.md` — the pre-flight checklist (security / correctness /
  performance / conventions) to walk in step 6.

## Reusable snippets (copy, don't reinvent)

- `assets/snippets/updated_at_trigger.sql` — the idiomatic `moddatetime` trigger for
  `updated_at`.
- `assets/snippets/helper_functions.sql` — `security definer` `stable` functions
  (`user_org_ids()`, `has_role()`) used by the team and RBAC patterns, written with the safe
  `set search_path = ''` guard.
- `assets/snippets/custom_access_token_hook.sql` — the RBAC pattern that puts a `user_role`
  claim in the JWT so policies read it with zero per-row table lookups.
- `assets/templates/declarative-schema.sql` — annotated template for a table file in
  `supabase/schemas/` with RLS, policies, grants, and indexes already in the right shape.
