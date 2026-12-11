"""A failing model call (e.g. a bad BYO key) must come back as a clean HTTP error, not a bare 500."""
from fastapi.testclient import TestClient

from promptdb.api import main


class _AuthError(Exception):
    status_code = 401


class _Graph:
    def __init__(self, exc):
        self.exc = exc

    def invoke(self, *_args, **_kwargs):
        raise self.exc


def _post(monkeypatch, exc):
    monkeypatch.setattr(main, "build_graph", lambda: _Graph(exc))
    monkeypatch.setattr(main, "_run_config", lambda q: {})
    client = TestClient(main.app, raise_server_exceptions=False)
    return client.post("/query", json={"question": "how many users?", "provider": "openai",
                                       "model": "gpt-4o-mini", "api_key": "sk-bad"})


def test_rejected_key_is_401_with_readable_detail(monkeypatch):
    r = _post(monkeypatch, _AuthError("invalid api key"))
    assert r.status_code == 401
    assert "key" in r.json()["detail"].lower()


def test_other_model_failure_is_502_with_detail(monkeypatch):
    r = _post(monkeypatch, RuntimeError("upstream exploded"))
    assert r.status_code == 502
    assert "upstream exploded" in r.json()["detail"]
