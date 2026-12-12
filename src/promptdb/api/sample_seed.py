"""Sample database config — points at an existing read-only database (the FireScope wildfire DB).

Used server-side only: the connection string never leaves the server, the agent is shown only an
allowlist of non-PII tables, and a guardrail blocks any query that references a denied table.
"""

import os


def sample_url() -> str | None:
    """Server-side connection string for the sample DB, or None if unconfigured."""
    return os.environ.get("PROMPTDB_SAMPLE_ADMIN_URL") or None


def sample_tables() -> list[str] | None:
    """Allowlist of tables shown to the agent for the sample DB (None = all)."""
    raw = os.environ.get("PROMPTDB_SAMPLE_TABLES", "").strip()
    names = [t.strip() for t in raw.split(",") if t.strip()]
    return names or None


def denied_tables() -> set[str]:
    """Tables a sample query must never touch, enforced by the guardrail (empty = show all)."""
    raw = os.environ.get("PROMPTDB_SAMPLE_DENY", "").strip()
    return {t.strip().lower() for t in raw.split(",") if t.strip()}


# The demo DB is a live project with real users: credentials, contact details and home locations
# are always guarded, whatever the env adds.
PII_COLUMNS = {"password_hash", "email", "contact_email", "contact_phone", "address", "lat", "lon"}
PII_TABLES = {"users", "user_locations", "notification_preferences", "user_overrides", "role_requests"}


def deny_columns() -> set[str]:
    """Columns the demo must never return — PII floor plus PROMPTDB_SAMPLE_DENY_COLUMNS."""
    raw = os.environ.get("PROMPTDB_SAMPLE_DENY_COLUMNS", "").strip()
    return PII_COLUMNS | {c.strip().lower() for c in raw.split(",") if c.strip()}


def star_guard_tables() -> set[str]:
    """Tables where `SELECT *` and whole-row reads are blocked (so they can't leak a denied column)."""
    raw = os.environ.get("PROMPTDB_SAMPLE_STAR_GUARD", "").strip()
    return PII_TABLES | {t.strip().lower() for t in raw.split(",") if t.strip()}
