#!/usr/bin/env python3
"""
lint_schema.py — static safety/perf checks for Supabase schemas.

Catches the silent footguns that Postgres and Supabase will NOT warn you about:
tables with RLS disabled, RLS tables with no policy, missing grants, `using (true)`,
un-wrapped auth.uid()/auth.jwt() in policies, missing indexes on RLS columns,
service_role in policies, and views without security_invoker.

Pure standard library — no install, runs anywhere with Python 3.8+.

Usage:
    python3 lint_schema.py path/to/schema.sql
    python3 lint_schema.py supabase/schemas/        # lints every *.sql in the dir
    python3 lint_schema.py a.sql b.sql ...

Exit code 0 if no errors (✗). Warnings (⚠) do not fail the run but should be reviewed.
Heuristic, not a full SQL parser: it reads schema DDL well, but trust your own review too.
"""

import re
import sys
import os
import glob

# ---------- input handling -------------------------------------------------------------------

def collect_sql(paths):
    files = []
    for p in paths:
        if os.path.isdir(p):
            files.extend(sorted(glob.glob(os.path.join(p, "**", "*.sql"), recursive=True)))
        elif os.path.isfile(p):
            files.append(p)
        else:
            print(f"  ! path not found: {p}")
    corpus = []
    for f in files:
        try:
            with open(f, "r", encoding="utf-8") as fh:
                corpus.append(fh.read())
        except Exception as e:
            print(f"  ! could not read {f}: {e}")
    return "\n".join(corpus), files


def strip_comments(sql):
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)   # block comments
    sql = re.sub(r"--[^\n]*", " ", sql)                      # line comments
    return sql


def norm(schema, table):
    schema = (schema or "public").strip().strip('"').lower()
    table = table.strip().strip('"').lower()
    return f"{schema}.{table}"


# ---------- extractors -----------------------------------------------------------------------

IDENT = r'(?:"[^"]+"|\w+)'

def find_tables(sql):
    pat = re.compile(
        r"create\s+table\s+(?:if\s+not\s+exists\s+)?(?:(" + IDENT + r")\.)?(" + IDENT + r")",
        re.IGNORECASE)
    return {norm(m.group(1), m.group(2)) for m in pat.finditer(sql)}


def find_rls_enabled(sql):
    pat = re.compile(
        r"alter\s+table\s+(?:only\s+)?(?:(" + IDENT + r")\.)?(" + IDENT +
        r")\s+enable\s+row\s+level\s+security",
        re.IGNORECASE)
    return {norm(m.group(1), m.group(2)) for m in pat.finditer(sql)}


def find_policies(sql):
    """Return list of (table, full_policy_body_lowercased)."""
    pat = re.compile(
        r"create\s+policy\s+(?:" + IDENT + r")\s+on\s+(?:(" + IDENT + r")\.)?(" + IDENT +
        r")(.*?);",
        re.IGNORECASE | re.DOTALL)
    out = []
    for m in pat.finditer(sql):
        out.append((norm(m.group(1), m.group(2)), m.group(3).lower()))
    return out


def find_indexes(sql):
    """table -> set of indexed column names (lowercased, first token of each col expr)."""
    pat = re.compile(
        r"create\s+(?:unique\s+)?index\s+(?:concurrently\s+)?(?:if\s+not\s+exists\s+)?"
        r"(?:" + IDENT + r"\s+)?on\s+(?:(" + IDENT + r")\.)?(" + IDENT + r")\s*(?:using\s+\w+\s*)?\(([^)]*)\)",
        re.IGNORECASE)
    idx = {}
    for m in pat.finditer(sql):
        table = norm(m.group(1), m.group(2))
        cols = m.group(3)
        for raw in cols.split(","):
            tok = raw.strip().strip('"').split()[0].lower() if raw.strip() else ""
            if tok:
                idx.setdefault(table, set()).add(tok)
    return idx


def find_table_blocks(sql):
    """table -> the text inside the outer (...) of its CREATE TABLE."""
    out = {}
    pat = re.compile(
        r"create\s+table\s+(?:if\s+not\s+exists\s+)?(?:(" + IDENT + r")\.)?(" + IDENT + r")\s*\(",
        re.IGNORECASE)
    for m in pat.finditer(sql):
        i = m.end() - 1  # at the opening paren
        depth = 0
        while i < len(sql):
            if sql[i] == "(":
                depth += 1
            elif sql[i] == ")":
                depth -= 1
                if depth == 0:
                    break
            i += 1
        out[norm(m.group(1), m.group(2))] = sql[m.end():i]
    return out


def split_top_level(body):
    """Split a CREATE TABLE body on top-level commas (ignoring commas inside parens)."""
    parts, depth, cur = [], 0, []
    for ch in body:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append("".join(cur)); cur = []
        else:
            cur.append(ch)
    if cur:
        parts.append("".join(cur))
    return parts


def find_implicit_indexes(sql):
    """Columns auto-indexed by Postgres: primary keys and unique constraints."""
    out = {}
    for table, body in find_table_blocks(sql).items():
        cols = set()
        for part in split_top_level(body):
            p = part.strip()
            low = p.lower()
            if not p:
                continue
            # table-level: primary key (a, b) / unique (a, b)
            mt = re.match(r"(?:constraint\s+\w+\s+)?(?:primary\s+key|unique)\s*\(([^)]*)\)", low)
            if mt:
                for c in mt.group(1).split(","):
                    cols.add(c.strip().strip('"').lower())
                continue
            if low.startswith(("foreign key", "check", "constraint", "exclude")):
                continue
            # inline column def with PRIMARY KEY or UNIQUE
            if "primary key" in low or re.search(r"\bunique\b", low):
                cols.add(p.split()[0].strip('"').lower())
        if cols:
            out[table] = cols
    return out


def find_grants(sql):
    pat = re.compile(
        r"grant\s+[^;]*?\s+on\s+(?:table\s+)?(?:(" + IDENT + r")\.)?(" + IDENT + r")\s+to\s",
        re.IGNORECASE)
    return {norm(m.group(1), m.group(2)) for m in pat.finditer(sql)}


def find_views(sql):
    """Return list of (view_name, has_security_invoker)."""
    pat = re.compile(
        r"create\s+(?:or\s+replace\s+)?(?:materialized\s+)?view\s+(?:(" + IDENT + r")\.)?(" +
        IDENT + r")(.*?)\bas\b",
        re.IGNORECASE | re.DOTALL)
    out = []
    for m in pat.finditer(sql):
        head = m.group(3).lower()
        out.append((norm(m.group(1), m.group(2)), "security_invoker" in head))
    return out


# columns that almost always need an index when they appear in a policy
COMMON_RLS_COLS = {
    "user_id", "owner_id", "author_id", "account_id", "profile_id",
    "org_id", "tenant_id", "team_id", "workspace_id", "company_id", "group_id",
}

def policy_columns(body):
    """Best-effort: columns the policy filters on (so they ought to be indexed)."""
    cols = set()
    for c in COMMON_RLS_COLS:
        if re.search(r"\b" + c + r"\b", body):
            cols.add(c)
    # `<col> in (select ...)`  and  `<col> = (select auth...)`
    for m in re.finditer(r"\b(\w+)\s+in\s*\(\s*select", body):
        cols.add(m.group(1).lower())
    for m in re.finditer(r"\b(\w+)\s*=\s*\(\s*select\s+auth\.", body):
        cols.add(m.group(1).lower())
    for m in re.finditer(r"\(\s*select\s+auth\.\w+\(\)[^)]*\)\s*=\s*(\w+)", body):
        cols.add(m.group(1).lower())
    cols.discard("select")
    return cols


# ---------- reporting ------------------------------------------------------------------------

class Report:
    def __init__(self):
        self.errors = 0
        self.warns = 0
        self.passes = 0
    def err(self, msg):  self.errors += 1; print(f"  \u2717 {msg}")
    def warn(self, msg): self.warns += 1;  print(f"  \u26a0 {msg}")
    def ok(self, msg):   self.passes += 1; print(f"  \u2713 {msg}")


def lint(sql, report):
    sql = strip_comments(sql)
    tables   = find_tables(sql)
    rls_on   = find_rls_enabled(sql)
    policies = find_policies(sql)
    indexes  = find_indexes(sql)
    implicit = find_implicit_indexes(sql)
    for t, cols in implicit.items():
        indexes.setdefault(t, set()).update(cols)
    grants   = find_grants(sql)
    views    = find_views(sql)

    pol_by_table = {}
    for t, body in policies:
        pol_by_table.setdefault(t, []).append(body)

    # only consider tables in exposed schemas for RLS rules
    public_tables = {t for t in tables if t.split(".")[0] in ("public",)}

    print("\nSECURITY")
    # 1. RLS enabled on every public table
    missing_rls = sorted(public_tables - rls_on)
    if missing_rls:
        for t in missing_rls:
            report.err(f"RLS not enabled on {t} — table is public over the Data API. "
                       f"Add: alter table {t} enable row level security;")
    elif public_tables:
        report.ok(f"RLS enabled on all {len(public_tables)} public table(s)")

    # 2. Every RLS-enabled table has at least one policy
    rls_no_policy = sorted(t for t in rls_on if t not in pol_by_table)
    for t in rls_no_policy:
        report.err(f"{t} has RLS enabled but no policy — every query returns empty. "
                   f"Add policies, or document this as intentionally restricted.")
    if rls_on and not rls_no_policy:
        report.ok("Every RLS-enabled table has at least one policy")

    # 3. using (true)
    flagged_true = False
    for t, body in policies:
        if re.search(r"using\s*\(\s*true\s*\)", body):
            report.warn(f"{t} has a policy with `using (true)` — exposes every row to the "
                        f"targeted role. Only OK for genuinely public data; add a comment if so.")
            flagged_true = True
    if policies and not flagged_true:
        report.ok("No unexplained `using (true)` policies")

    # 4. service_role in policy
    flagged_sr = False
    for t, body in policies:
        if "service_role" in body:
            report.err(f"{t} policy references service_role — it bypasses RLS and is server-only; "
                       f"it must never appear in a policy.")
            flagged_sr = True
    if policies and not flagged_sr:
        report.ok("No policy references service_role")

    # 5. views with security_invoker
    inv_ok = True
    for v, has_inv in views:
        if not has_inv:
            report.warn(f"view {v} is not declared `with (security_invoker = true)` — it will "
                        f"bypass the underlying tables' RLS (PG15+ needed for invoker).")
            inv_ok = False
    if views and inv_ok:
        report.ok("All views use security_invoker")

    print("\nCORRECTNESS")
    # 6. explicit grants (2026)
    no_grant = sorted(t for t in public_tables if t not in grants)
    for t in no_grant:
        report.warn(f"{t} has no GRANT — as of 2026 it is unreachable over the Data API. "
                    f"Add e.g.: grant select, insert, update, delete on {t} to authenticated;")
    if public_tables and not no_grant:
        report.ok("Every public table has an explicit grant")

    print("\nPERFORMANCE")
    # 7. indexes on RLS columns
    idx_issue = False
    for t, bodies in pol_by_table.items():
        wanted = set()
        for b in bodies:
            wanted |= policy_columns(b)
        have = indexes.get(t, set())
        # a column on the table itself is what we care about; ignore obvious foreign-table refs
        for c in sorted(wanted):
            if c not in have:
                report.warn(f"{t}: column `{c}` is used in a policy but has no index — RLS will "
                            f"force a sequential scan. Add: create index on {t} ({c});")
                idx_issue = True
    if pol_by_table and not idx_issue:
        report.ok("RLS-referenced columns appear to be indexed")

    # 8. auth.uid()/auth.jwt() wrapped in (select ...)
    wrap_issue = False
    for t, body in policies:
        raw = len(re.findall(r"auth\.(?:uid|jwt)\s*\(\s*\)", body))
        wrapped = len(re.findall(r"\(\s*select\s+auth\.(?:uid|jwt)\s*\(\s*\)", body))
        if raw > wrapped:
            report.warn(f"{t}: auth.uid()/auth.jwt() not wrapped in `(select …)` in a policy — "
                        f"it re-runs per row. Use `(select auth.uid())` for an initPlan cache.")
            wrap_issue = True
    if policies and not wrap_issue:
        report.ok("auth.* calls in policies are wrapped in (select …)")

    return tables, policies


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    sql, files = collect_sql(argv[1:])
    if not sql.strip():
        print("No SQL found to lint.")
        return 2

    print(f"Linting {len(files)} file(s): {', '.join(os.path.basename(f) for f in files)}")
    report = Report()
    tables, policies = lint(sql, report)

    print("\n" + "-" * 60)
    print(f"  {len(tables)} table(s), {len(policies)} policy/policies scanned")
    print(f"  \u2713 {report.passes} passed   \u26a0 {report.warns} warning(s)   "
          f"\u2717 {report.errors} error(s)")
    if report.errors:
        print("  Result: FAIL — fix the \u2717 items before shipping this schema.")
        return 1
    if report.warns:
        print("  Result: PASS WITH WARNINGS — review each \u26a0 above.")
        return 0
    print("  Result: CLEAN \U0001f7e2")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
