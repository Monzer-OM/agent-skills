# supabase-schema-architect

A cross-tool [Agent Skill](https://agentskills.io) that turns a plain-language description of an
app into a **production-grade Supabase / PostgreSQL schema** — correct relational model,
Row Level Security that's both safe and fast, multi-tenant isolation, RBAC, indexes, triggers,
and ready-to-apply declarative-schema + migration files.

It encodes the things that silently break Supabase apps: RLS left disabled (public data), RLS
enabled with no policy (empty results, no error), un-indexed RLS columns (3-minute queries),
un-wrapped `auth.uid()` (per-row function calls), and — new in 2026 — missing table grants. Every
schema it produces is checked by a bundled, dependency-free linter before it's handed to you.

Works in **Claude Code**, **opencode**, **Codex**, and any agent that supports the open `SKILL.md`
standard.

---

## Install

**Recommended — works in Claude Code, opencode, and Codex** via the cross-tool installer:

```bash
npx skills add Monzer-OM/agent-skills --skill supabase-schema-architect
```

**Codex** — inside a Codex session you can also use the built-in installer:

```text
$skill-installer install https://github.com/Monzer-OM/agent-skills/tree/main/skills/supabase-schema-architect
```

**Manual (any agent)** — clone and copy into your skills directory:

```bash
git clone https://github.com/Monzer-OM/agent-skills
cp -r agent-skills/skills/supabase-schema-architect ~/.claude/skills/    # Claude Code
# …or ~/.codex/skills/ (Codex) · ~/.config/opencode/skills/ (opencode) · .claude/skills/ (project-local)
```

> Native Claude Code `/plugin marketplace add` support can be enabled by adding a
> `.claude-plugin/marketplace.json` catalog at the repo root — optional, since `npx skills add`
> already covers Claude Code.

---

## What it does

Ask your agent something like *“design the database for a multi-tenant invoicing app where each
company has admins and members”* and the skill drives it to:

1. Pull out the entities, relationships, and — crucially — the **access rules**.
2. Model the tables (keys, constraints, timestamps, FKs) using sane conventions.
3. Pick the right **RLS pattern** (ownership / team / RBAC / public-read) with the performance and
   security fixes already baked in.
4. Add indexes on every RLS and foreign-key column.
5. Emit **declarative schema files** + a generated migration, with explicit grants.
6. **Lint the result** and show you a clean report.

## What's inside

```
supabase-schema-architect/
├── SKILL.md                       # workflow + non-negotiable principles
├── references/
│   ├── rls-patterns.md            # ownership / team / RBAC / public-read, annotated + perf rules
│   ├── multi-tenant.md            # tenant isolation strategies + the fast membership pattern
│   ├── schema-design.md           # naming, keys, constraints, indexing, JSONB, 2026 grants
│   └── review-checklist.md        # pre-flight security / correctness / performance checklist
├── assets/
│   ├── snippets/                  # moddatetime trigger, security-definer helpers, JWT RBAC hook
│   └── templates/                 # annotated declarative-schema table template
└── scripts/
    └── lint_schema.py             # pure-stdlib linter for the silent footguns
```

## The linter

Standalone and useful on its own — run it against any Supabase schema, not just generated ones:

```bash
python3 scripts/lint_schema.py supabase/schemas/
```

It flags: tables with RLS off, RLS tables with no policy, missing grants, `using (true)`,
un-wrapped `auth.uid()`/`auth.jwt()`, missing indexes on RLS columns, `service_role` in policies,
and views without `security_invoker`. Exit code is non-zero when any hard error is found, so you
can drop it into CI.

## Sourcing

The RLS performance rules, the 2026 grants change, declarative-schema workflow, and RBAC-via-JWT
hook are based on Supabase's official documentation and release notes. Patterns are distilled from
real production multi-tenant schemas.

## License

MIT.
