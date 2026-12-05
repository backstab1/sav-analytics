from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.dialects import postgresql, sqlite

from sav_analytics.api import app
from sav_analytics.api_dependencies import get_settings
from sav_analytics.auth.store import AuthStore
from sav_analytics.db.schema import audit_log, users
from sav_analytics.repository import ProjectRepository
from sav_analytics.settings import Settings


def test_stream_limit_accepts_requests_without_content_length_until_budget() -> None:
    def data():
        for _ in range(3):
            yield b"x" * 8192

    with TestClient(app) as client:
        response = client.post(
            "/api/auth/login", content=data(), headers={"Content-Type": "application/json"},
        )
    assert response.request.headers.get("content-length") is None
    assert response.status_code == 413
    assert response.headers["cache-control"] == "no-store"


def test_validation_does_not_echo_credential_or_other_input() -> None:
    with TestClient(app) as client:
        response = client.post("/api/auth/login", json={"username": "", "password": "private" * 50})
    assert response.status_code == 422
    assert "private" not in response.text
    assert all("input" not in error and "ctx" not in error for error in response.json()["detail"])


def test_hardened_public_surface_excludes_setup_and_development_docs(monkeypatch) -> None:
    monkeypatch.setenv("SAV_ANALYTICS_HARDEN_PUBLIC_ROUTES", "true")
    get_settings.cache_clear()
    with TestClient(app) as client:
        for path in ("/docs", "/openapi.json", "/redoc", "/prototypes/"):
            assert client.get(path).status_code == 404
        assert client.post("/api/auth/setup", json={}).status_code == 404
        assert client.get("/api/health").status_code == 200


def test_ai_endpoint_security_is_a_production_policy() -> None:
    settings = Settings(
        _env_file=None, require_https_ai=True,
        assistant_base_url="http://provider.example/v1", assistant_model="test",
    )
    assert not settings.assistant_enabled
    settings.assistant_base_url = "https://provider.example/v1"
    assert settings.assistant_enabled


def test_sql_uses_literal_parameters_on_both_supported_dialects() -> None:
    ordinary_name = "O'Reilly 50%"
    auth = select(users).where(users.c.username == ordinary_name)
    audit = select(audit_log).where(audit_log.c.action == ordinary_name)
    for dialect in (sqlite.dialect(), postgresql.dialect()):
        for statement in (auth, audit):
            bound = statement.compile(dialect=dialect)
            assert ordinary_name not in str(bound)
            assert list(bound.params.values()) == [ordinary_name]


def test_admin_audit_filter_treats_search_as_a_literal(tmp_path: Path) -> None:
    store = AuthStore(ProjectRepository(tmp_path / "projects", 10_000_000).engine)
    normal = "O'Reilly 50%"
    store.audit(normal, username="analyst")
    store.audit("O'Reilly 500", username="analyst")
    matching = store.audit_entries(action=normal)
    assert [row["action"] for row in matching] == [normal]
