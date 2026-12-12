"""Read-only SQL guardrails: only a single SELECT/WITH query is allowed through.

This is defense-in-depth on top of the read-only DB connection — it rejects mutations
*before* execution and gives the agent a clear error to self-correct from.
"""

import re
from typing import Optional

import sqlglot
from sqlglot import exp

# Statement-initiating mutation keywords. A read-only SELECT never contains these as
# bare tokens. \b treats "_" as a word char, so "last_update" does NOT match "update".
_MUTATION_RE = re.compile(
    r"\b(insert|update|delete|drop|alter|truncate|attach|detach)\b", re.IGNORECASE
)

# Table referenced after FROM or JOIN (optionally schema-qualified / quoted).
_TABLE_RE = re.compile(r'\b(?:from|join)\s+["\']?(?:\w+\.)?(\w+)', re.IGNORECASE)

# Whole-row serializers return every column without naming any (e.g. row_to_json(u)).
_WHOLE_ROW_RE = re.compile(
    r"\b(?:row_to_json|to_jsonb?|json_agg|jsonb_agg|json_object_agg|jsonb_object_agg|hstore|row)\s*\(",
    re.IGNORECASE,
)

# Postgres U&"\0065mail" spells a column without its letters; nothing in the demo needs it.
_UNICODE_IDENT_RE = re.compile(r"\bu&|\buescape\b", re.IGNORECASE)

# Catalog/admin helpers and functions that execute SQL passed as a string.
_DANGER_FN_RE = re.compile(
    r"_to_xml|xmlschema|^pg_|^lo_|^dblink|^ts_stat$|^current_setting$|^set_config$|^query_to"
)

# Values that must never leave the demo even if a query slips past the column guard.
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_HASH_RE = re.compile(r"(?:\$2[aby]?\$|\$argon2|scrypt:|pbkdf2:)\S+")


def validate_sql(sql: str) -> Optional[str]:
    """Return an error string if `sql` is not a safe single read-only query, else None."""
    if not sql or not sql.strip():
        return "empty query"
    s = sql.strip().rstrip(";").strip()
    if ";" in s:
        return "multiple statements are not allowed; submit a single SELECT"
    tokens = s.split()
    first = tokens[0].lower() if tokens else ""
    if first not in ("select", "with"):
        return f"only read-only SELECT/WITH queries are allowed (started with '{first}')"
    m = _MUTATION_RE.search(s)
    if m:
        return f"forbidden mutation keyword: '{m.group(1).lower()}'"
    return None


def validate_table_access(sql: str, denied: set[str]) -> Optional[str]:
    """Reject a query that reads from a denied table (e.g. PII tables on the sample DB)."""
    if not denied:
        return None
    refs = {t.lower() for t in _TABLE_RE.findall(sql)}
    blocked = refs & denied
    if blocked:
        return f"this sample database does not expose: {', '.join(sorted(blocked))}"
    return None


def validate_credentials(sql: str, deny_columns: set[str], star_tables: set[str]) -> Optional[str]:
    """Keep PII out of the public demo. Parses the query (regex over SQL text was bypassable) and
    blocks: any identifier naming a denied column; a wildcard or whole-row reference (`u`, `u::text`,
    `(u).*`, `TABLE users`) when a guarded table is read; system catalogs (pg_stats leaks values);
    and functions that serialize rows or run SQL from a string (query_to_xml, ts_stat, dblink...)."""
    if not deny_columns and not star_tables:
        return None
    if _UNICODE_IDENT_RE.search(sql):
        return "unicode-escaped identifiers are not allowed in the demo"
    try:
        tree = sqlglot.parse_one(sql, read="postgres")
    except sqlglot.errors.SqlglotError:
        return "the demo could not parse this query; write a plain SELECT with named columns"
    deny = {c.lower() for c in deny_columns}
    stars = {t.lower() for t in star_tables}
    ctes = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    tables = [t for t in tree.find_all(exp.Table) if t.name.lower() not in ctes]
    for t in tables:
        if (t.db and t.db.lower() != "public") or t.name.lower().startswith("pg_"):
            return f"the demo only exposes its own tables, not '{t.sql()}'"
    for i in tree.find_all(exp.Identifier):
        if i.name.lower() in deny:
            return f"the demo does not expose the '{i.name.lower()}' column"
    for f in tree.find_all(exp.Func):
        name = (f.name if isinstance(f, exp.Anonymous) else f.sql_name()).lower()
        if _DANGER_FN_RE.search(name):
            return f"the function '{name}' is not allowed in the demo"
    guarded = next((t.name.lower() for t in tables if t.name.lower() in stars), None)
    if not guarded:
        return None
    # A bare relation name used as a value is the whole row (Postgres composite), e.g. SELECT u FROM users u.
    rels = ctes | {t.name.lower() for t in tables} | {a.name.lower() for a in tree.find_all(exp.TableAlias)}
    for c in tree.find_all(exp.Column):
        if not c.table and c.name.lower() in rels:
            return f"whole-row references are not allowed on '{guarded}' in the demo; name the columns"
    for s in tree.find_all(exp.Star):
        if not isinstance(s.parent, exp.Count):
            return f"select explicit columns instead of * from '{guarded}' in the demo"
    for f in tree.find_all(exp.Func):
        if _WHOLE_ROW_RE.match(f"{(f.name if isinstance(f, exp.Anonymous) else f.sql_name()).lower()}("):
            return f"whole-row functions are not allowed on '{guarded}' in the demo; name the columns"
    return None


def redact_pii(rows: list[list]) -> list[list]:
    """Mask emails and password hashes in result cells (demo defense-in-depth behind the guards)."""
    def clean(v):
        if v is None or isinstance(v, (int, float, bool)):
            return v
        s = str(v)
        out = _HASH_RE.sub("[redacted]", _EMAIL_RE.sub("[redacted email]", s))
        return v if out == s else out
    return [[clean(v) for v in r] for r in rows]
