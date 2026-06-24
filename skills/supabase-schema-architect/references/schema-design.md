# Schema Design Conventions

How to model the tables themselves: names, keys, types, constraints, and indexes. Good modeling
makes invalid states unrepresentable and keeps queries fast. RLS is covered separately in
`rls-patterns.md`.

## Naming

- **snake_case** for everything (tables, columns, functions, indexes). Postgres folds unquoted
  identifiers to lowercase, so mixed-case names force quoting forever.
- **Plural table names** (`projects`, `memberships`), **singular columns** (`created_at`).
- **Foreign key columns** end in `_id` and name their target: `org_id`, `author_id`.
- **Indexes** read as `{table}_{cols}_idx`; constraints as `{table}_{col}_key`/`_check`.
- Be consistent above all — a predictable name is one you don't have to look up.

## Primary keys

- **`uuid` with `default gen_random_uuid()`** is the safe default for anything user-facing or
  exposed over the API: ids are unguessable and non-enumerable, and they merge across
  environments and distributed inserts without collision.
- **`bigint generated always as identity`** is better for high-volume internal tables where ids
  never leave the backend and you want compact, ordered keys and smaller indexes.
- Avoid `serial` (legacy); use `identity`. Avoid natural keys as primary keys — use a surrogate
  key and put a `unique` constraint on the natural key.

## Timestamps

Give essentially every table:

```sql
created_at timestamptz not null default now(),
updated_at timestamptz not null default now()
```

Use `timestamptz`, never `timestamp` — you want timezone-aware instants. Keep `updated_at` honest
with the `moddatetime` trigger in `assets/snippets/updated_at_trigger.sql` rather than trusting
clients to set it.

## Foreign keys and delete behavior

Always declare foreign keys — they keep referential integrity and document the model. Choose the
`on delete` action deliberately, because the default (`no action`) will block deletes in ways that
surprise people:

- `on delete cascade` — child rows are meaningless without the parent (a note's owner, an org's
  memberships). Most common.
- `on delete restrict` / `no action` — deletion should be refused while children exist (don't let
  an org with open invoices be deleted).
- `on delete set null` — the link is optional and the child outlives the parent (a post whose
  category was removed). Requires a nullable column.

Index every foreign key column — Postgres does **not** create that index automatically, and FKs
are constantly used in joins and RLS.

## Enums vs. lookup tables

- **`check` constraint with a small fixed set** (`status text not null check (status in
  ('draft','active','archived'))`) — simplest; fine when values rarely change.
- **Postgres `enum` type** — type-safe and compact, but adding/removing values is a migration and
  reordering is painful. Good for truly stable sets.
- **Lookup table + FK** — when values carry metadata (label, sort order, is_active) or are managed
  by users/admins. Most flexible; costs a join.

Default to a `check` constraint for stable internal sets; reach for a lookup table once the set is
user-managed or needs attributes.

## Constraints — encode invariants in the database

Every invariant the schema can express is a class of bug the application can't cause:

- `not null` on anything that must always be present (especially tenant keys and FKs).
- `unique` (single or composite) for natural keys and "one per X" rules
  (`unique (org_id, slug)`).
- `check` for value rules (`check (price >= 0)`, `check (ends_at > starts_at)`).
- Composite primary keys for pure join tables (`primary key (user_id, org_id)`).

## Soft vs. hard deletes

- **Hard delete** (row removed) by default — simpler, and RLS/constraints behave predictably.
- **Soft delete** (`deleted_at timestamptz`) when you need recovery, audit, or referential history.
  If you soft-delete, your `select` RLS/policies and queries must filter `deleted_at is null`, and
  a partial index helps: `create index … on t (org_id) where deleted_at is null;`. Don't mix the
  two models in one table.

## Indexing

Index with intent — every index speeds reads but slows writes and uses space.

- **Every foreign key** and **every column used in an RLS policy** (the big two).
- **Columns in common `where`, `order by`, and `join` clauses.** Put the most selective /
  most-filtered column first in a composite index; in multi-tenant schemas that's usually the
  tenant key (`(org_id, created_at desc)`).
- **Partial indexes** for queries that always include a constant predicate
  (`where deleted_at is null`, `where status = 'active'`).
- **GIN index** for `jsonb` containment queries and full-text search.
- Don't index low-cardinality columns alone (a lone boolean), tiny tables, or columns nothing
  filters on.

## JSONB — when structure is genuinely dynamic

Reach for `jsonb` for free-form metadata, third-party payloads, or per-tenant custom fields — not
as a way to avoid modeling. If you query or constrain a field regularly, it should be a real
column. When you do use `jsonb`, index it with GIN and consider a `check` validating required keys.

## Schemas and exposure

- Keep application tables in `public` (the Data-API-exposed schema) and put helper functions that
  could leak data if called directly into a **private schema** that isn't exposed.
- `security definer` functions must set `search_path = ''` and schema-qualify every reference.

## Grants (2026 requirement)

As of 2026, Supabase no longer auto-grants access to new `public` tables — a table with no grant
is invisible over the Data API regardless of RLS. Grant explicitly, per role, and keep `anon` as
narrow as possible:

```sql
grant select, insert, update, delete on public.projects to authenticated;
grant select on public.posts to anon;            -- only if anonymous read is intended
```

Think of it as two independent gates: the **grant** decides whether a role may touch the table at
all; **RLS** decides which rows. You need both.

## A complete table, end to end

```sql
create table public.projects (
  id          uuid primary key default gen_random_uuid(),
  org_id      uuid not null references public.organizations (id) on delete cascade,
  name        text not null,
  status      text not null default 'active'
                check (status in ('active', 'archived')),
  created_at  timestamptz not null default now(),
  updated_at  timestamptz not null default now(),
  unique (org_id, name)
);

alter table public.projects enable row level security;

create index projects_org_id_idx         on public.projects (org_id);
create index projects_org_created_at_idx  on public.projects (org_id, created_at desc);

create trigger projects_updated_at before update on public.projects
  for each row execute procedure extensions.moddatetime (updated_at);

grant select, insert, update, delete on public.projects to authenticated;

-- + the four RLS policies from rls-patterns.md (§4 for the multi-tenant shape)
```
