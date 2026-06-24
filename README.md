# agent-skills

Open-source [Agent Skills](https://agentskills.io) by [monzer.dev](https://monzer.dev) —
cross-tool skills built on the open `SKILL.md` standard. They work in **Claude Code**,
**opencode**, **Codex**, and any other agent that supports the standard.

## Skills

| Skill | What it does |
|---|---|
| [`supabase-schema-architect`](./skills/supabase-schema-architect) | Designs production-grade Supabase / PostgreSQL schemas from a plain-language description — relational model, RLS (correct *and* fast), multi-tenant isolation, RBAC, indexes, migrations — and lints the result for the silent footguns. |

## Install

Pick any skill and install it with the universal cross-tool installer (works in Claude Code,
opencode, Codex, and more):

```bash
npx skills add Monzer-OM/agent-skills --skill supabase-schema-architect
```

Per-tool native methods and manual install are documented in each skill's own README.

## License

MIT — see [LICENSE](./LICENSE).
