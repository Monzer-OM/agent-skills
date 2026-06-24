# Review Checklist

Walk this before presenting any schema. Items marked **[lint]** are checked automatically by
`scripts/lint_schema.py`; the rest need human judgment. A schema isn't done until every security
and correctness item passes.

## Security

- [ ] **[lint]** Every table in `public` has `enable row level security`.
- [ ] **[lint]** Every RLS-enabled table has at least one policy (no accidental empty tables).
- [ ] **[lint]** No `using (true)` except on data that is genuinely public — and where it exists,
      a comment says so.
- [ ] **[lint]** No policy references `service_role`.
- [ ] **[lint]** Views that should honor RLS use `with (security_invoker = true)`.
- [ ] `with check` is present on every `insert` and `update` policy (a user can't write rows they
      couldn't read).
- [ ] The client cannot set its own `user_id` / `org_id` / role to escalate — ownership is
      enforced by `with check`, and role claims come only from the auth hook.
- [ ] `security definer` functions set `search_path = ''` and schema-qualify every reference.
- [ ] Functions that could leak data if called directly live in a non-exposed schema.
- [ ] In multi-tenant schemas, every tenant-scoped table actually carries the tenant key and
      scopes by it — no table relies on a join to a parent for isolation.

## Correctness

- [ ] **[lint]** Every table has explicit `grant` statements (2026 requirement).
- [ ] `update` policies are paired with a working `select` policy (or updates silently hit 0 rows).
- [ ] Foreign keys declare a deliberate `on delete` action (not an accidental default).
- [ ] `not null` is set on every column that must always be present — tenant keys and FKs above all.
- [ ] Invariants are expressed as `check` / `unique` constraints, not left to application code.
- [ ] Declarative schema files sort so parent tables precede their dependents.
- [ ] Anything `supabase db diff` can't capture (auth triggers, realtime publications, some grants,
      seed data) is called out as a separate hand-written migration.

## Performance

- [ ] **[lint]** Every column used in a policy is indexed (`user_id`, `org_id`/`tenant_id`,
      membership keys).
- [ ] **[lint]** `auth.uid()`, `auth.jwt()`, and helper functions in policies are wrapped in
      `(select …)`.
- [ ] Every foreign key column is indexed.
- [ ] Policies avoid correlated joins; membership uses `col in (select helper())`.
- [ ] Composite indexes lead with the tenant key for multi-tenant query patterns.
- [ ] No obvious over-indexing (lone booleans, tiny tables).

## Conventions

- [ ] snake_case throughout; plural tables, singular columns; FKs named `*_id`.
- [ ] `uuid` primary keys for API-exposed tables (or a justified `bigint identity`).
- [ ] `created_at` / `updated_at` present and `timestamptz`; `updated_at` maintained by trigger.
- [ ] Policy and constraint names are descriptive enough to read in a diff.

## Communicating the result

- [ ] Led with a plain-language overview of the model and how access works.
- [ ] Showed the clean linter output.
- [ ] Flagged any assumptions made (tenancy model, role set, scale) so the user can correct them.
