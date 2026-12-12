"""P2 verification: read-only guardrails + the self-correction loop (no LLM required)."""

from langgraph.graph import END, START, StateGraph

from promptdb.agent import graph as G
from promptdb.agent.guardrails import redact_pii, validate_credentials, validate_sql, validate_table_access
from promptdb.agent.state import AgentState


def test_credential_guard():
    cols, stars = {"password_hash"}, {"users"}
    assert validate_credentials("SELECT id, email FROM users", cols, stars) is None       # non-credential cols ok
    assert validate_credentials("SELECT password_hash FROM users", cols, stars) is not None
    assert validate_credentials("SELECT u.password_hash FROM users u", cols, stars) is not None
    assert validate_credentials("SELECT * FROM users", cols, stars) is not None            # star could leak it
    assert validate_credentials("SELECT * FROM news_articles", cols, stars) is None        # star fine elsewhere
    assert validate_credentials("SELECT COUNT(*) FROM users", cols, stars) is None          # count(*) is not a wildcard
    assert validate_credentials("SELECT 1", set(), set()) is None


def test_demo_pii_floor_and_whole_row_guard():
    from promptdb.api.sample_seed import deny_columns, star_guard_tables
    cols, stars = deny_columns(), star_guard_tables()
    assert {"email", "password_hash", "contact_phone", "address"} <= cols
    assert validate_credentials("SELECT email FROM users", cols, stars) is not None
    assert validate_credentials("SELECT r.name, COUNT(*) FROM users u JOIN roles r ON r.id=u.role_id GROUP BY r.name", cols, stars) is None
    assert validate_credentials("SELECT row_to_json(u) FROM users u", cols, stars) is not None
    assert validate_credentials("SELECT json_agg(ul) FROM user_locations ul", cols, stars) is not None
    assert validate_credentials("SELECT title, ROW_NUMBER() OVER () FROM news_articles", cols, stars) is None
    assert validate_credentials("SELECT tile_lat, kbdi FROM feature_cache_kbdi", cols, stars) is None


def test_demo_guard_blocks_agy_bypasses():
    """Bypasses found by an adversarial review of the regex guard (2026-12-11); each must stay blocked."""
    from promptdb.api.sample_seed import deny_columns, star_guard_tables
    cols, stars = deny_columns(), star_guard_tables()
    for sql in [
        "SELECT reverse(u::text) FROM users u",
        "SELECT ul FROM user_locations ul",
        "SELECT reverse(string_agg(u::text, chr(10))) FROM users u",
        "SELECT reverse(json_build_object('r', u)::text) FROM users u",
        "SELECT ALL * FROM user_locations",
        "SELECT /*x*/ * FROM user_locations",
        "SELECT DISTINCT ON (id) * FROM user_locations",
        'SELECT "u".* FROM user_locations "u"',
        "SELECT (u).* FROM user_locations u",
        "SELECT u . * FROM user_locations u",
        "SELECT reverse(row_to_json/*x*/(u)::text) FROM users u",
        'SELECT reverse("row_to_json"(u)::text) FROM users u',
        r'SELECT reverse(U&"\0065mail"), reverse(U&"\0070assword_hash") FROM users',
        r'SELECT * FROM U&"\0075ser_locations"',
        "SELECT tablename, reverse(most_common_vals::text) FROM pg_stats WHERE schemaname = 'public'",
        "SELECT * FROM information_schema.columns",
        "SELECT reverse(schema_to_xml('public', true, false, '')::text)",
        "SELECT reverse(query_to_xml('SELECT ' || chr(101) || 'mail FROM ' || 'us' || 'ers', false, true, '')::text)",
        "SELECT reverse(table_to_xml('users'::regclass, true, false, '')::text)",
        "WITH t AS (TABLE users) SELECT reverse(t::text) FROM t",
        "SELECT (u::text)::int FROM users u",
        'SELECT reverse("email") FROM users',
        "SELECT a.x FROM (SELECT ul AS x FROM user_locations ul) a",
        "SELECT s FROM (SELECT id, address FROM user_locations) s",
    ]:
        assert validate_credentials(sql, cols, stars) is not None, sql
    # ordinary demo questions still pass
    for sql in [
        "SELECT r.name, COUNT(*) FROM users u JOIN roles r ON r.id = u.role_id GROUP BY r.name ORDER BY 2 DESC",
        "SELECT * FROM news_articles LIMIT 5",
        "SELECT u.id, COUNT(a.id) FROM users u LEFT JOIN alerts a ON a.user_id = u.id GROUP BY u.id",
        "WITH c AS (SELECT user_id, COUNT(*) n FROM user_locations GROUP BY user_id) SELECT user_id, n FROM c",  # * over a guarded CTE is blocked on purpose
        "SELECT name, zip_code FROM user_locations WHERE created_at > now() - interval '7 days'",
    ]:
        assert validate_credentials(sql, cols, stars) is None, sql


def test_redact_pii():
    rows = [[1, "a.b+c@uni.edu", "(1,x@y.com,scrypt:32768:8:1$abc$def)", None, 2.5, "breaking"]]
    out = redact_pii(rows)[0]
    assert out[0] == 1 and out[3] is None and out[4] == 2.5 and out[5] == "breaking"
    assert "@" not in out[1] and "@" not in out[2] and "scrypt" not in out[2]


def test_denied_table_access_blocked():
    denied = {"users", "user_locations"}
    assert validate_table_access("SELECT * FROM zone_risk_cache", denied) is None
    assert validate_table_access("SELECT email FROM users", denied) is not None
    assert validate_table_access("SELECT z.id FROM zone z JOIN user_locations ul ON z.id=ul.zone_id", denied) is not None
    # case-insensitive + schema-qualified
    assert validate_table_access("SELECT * FROM public.USERS", denied) is not None
    # no denylist → allow anything
    assert validate_table_access("SELECT * FROM users", set()) is None


def test_validator_allows_select_and_with():
    assert validate_sql("SELECT * FROM Artist") is None
    assert validate_sql("WITH x AS (SELECT 1) SELECT * FROM x") is None
    # \b boundary: a column like last_update must not trip the mutation scan
    assert validate_sql("SELECT last_update FROM t") is None


def test_validator_blocks_mutations_and_stacking():
    assert validate_sql("DELETE FROM Customer") is not None
    assert validate_sql("DROP TABLE Artist") is not None
    assert validate_sql("UPDATE Track SET Name='x'") is not None
    assert validate_sql("INSERT INTO Artist VALUES (1,'x')") is not None
    assert validate_sql("SELECT 1; DROP TABLE Artist") is not None  # stacked statements
    assert validate_sql("") is not None


def test_self_correction_recovers_from_bad_query():
    """First generated query errors; the loop feeds the error back and the retry succeeds."""
    calls = {"n": 0}

    def fake_writer(state):
        calls["n"] += 1
        sql = "SELECT * FROM NoSuchTable" if calls["n"] == 1 else "SELECT Name FROM Artist LIMIT 3"
        return {"sql": sql, "attempts": state.get("attempts", 0) + 1, "error": None}

    def route_validate(state):
        if not state.get("error"):
            return "sql_executor"
        return "sql_writer" if state.get("attempts", 0) < G.MAX_ATTEMPTS else END

    def route_execute(state):
        if not state.get("error"):
            return END
        return "sql_writer" if state.get("attempts", 0) < G.MAX_ATTEMPTS else END

    g = StateGraph(AgentState)
    g.add_node("sql_writer", fake_writer)
    g.add_node("sql_validator", G.sql_validator)
    g.add_node("sql_executor", G.sql_executor)
    g.add_edge(START, "sql_writer")
    g.add_edge("sql_writer", "sql_validator")
    g.add_conditional_edges("sql_validator", route_validate, ["sql_executor", "sql_writer", END])
    g.add_conditional_edges("sql_executor", route_execute, ["sql_writer", END])
    compiled = g.compile()

    result = compiled.invoke({"question": "names of artists"})

    assert calls["n"] == 2, "writer should have been called twice (fail then recover)"
    assert result.get("attempts") == 2
    assert result.get("rows"), "recovered query should return rows"
    assert result.get("error") is None
