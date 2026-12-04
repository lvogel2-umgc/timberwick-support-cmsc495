"""
Authors: Jacob Wills-Brennan, Luke Vogel

Platform tests: configuration validation, security headers, error handling, the web UI,
database migrations (fresh install and upgrade from the Alpha), the seed script, and the CRM
adapter.
"""

import os
import sqlite3
import sys
from contextlib import closing
from dataclasses import replace

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select, text

from app import seed
from app.auth import verify_password
from app.config import (
    DEV_SECRET_KEY,
    ConfigurationError,
    RateLimit,
    load_settings,
    parse_rate_limit,
    validate_settings,
)
from app.crm import DemoCRMAdapter
from app.database import Base, init_db, make_engine, make_session_factory, run_migrations
from app.main import create_app
from app.models import Article, Conversation, User
from app.seed import seed_demo_users, seed_sample_conversations
from tests.helpers import DATA_DIR, assert_error

# -- Configuration -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("10/minute", RateLimit(10, 60)),
        ("5 / hour", RateLimit(5, 3600)),
        ("1/day", RateLimit(1, 86400)),
    ],
)
def test_parse_rate_limit(value, expected):
    assert parse_rate_limit(value) == expected


@pytest.mark.parametrize("value", ["ten/minute", "10/fortnight", "10", "0/minute"])
def test_parse_rate_limit_rejects_bad_values(value):
    with pytest.raises(ConfigurationError):
        parse_rate_limit(value)


def test_load_settings_reads_the_environment(monkeypatch):
    monkeypatch.setenv("CONFIDENCE_THRESHOLD", "0.75")
    monkeypatch.setenv("CHAT_RATE_LIMIT", "3/second")
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("COOKIE_SECURE", "yes")
    settings = load_settings()
    assert settings.confidence_threshold == 0.75
    assert settings.chat_rate_limit == RateLimit(3, 1)
    assert settings.cookie_secure is True
    assert not settings.is_production


@pytest.mark.parametrize(
    "overrides",
    [
        {"app_env": "staging"},
        {"ai_reply_mode": "magic"},
        {"confidence_threshold": 1.5},
    ],
)
def test_invalid_settings_are_rejected(settings, overrides):
    with pytest.raises(ConfigurationError):
        validate_settings(replace(settings, **overrides))


def test_production_requires_safe_settings(settings, monkeypatch):
    production = replace(settings, app_env="production", secret_key="x" * 40, cookie_secure=True)
    for name in ("DEMO_CUSTOMER_PASSWORD", "DEMO_AGENT_PASSWORD", "DEMO_LEAD_PASSWORD"):
        monkeypatch.setenv(name, f"strong-{name.lower()}")
    validate_settings(production)  # all good

    with pytest.raises(ConfigurationError, match="SECRET_KEY"):
        validate_settings(replace(production, secret_key=DEV_SECRET_KEY))
    with pytest.raises(ConfigurationError, match="COOKIE_SECURE"):
        validate_settings(replace(production, cookie_secure=False))
    monkeypatch.setenv("DEMO_AGENT_PASSWORD", "agent-demo-pass")
    with pytest.raises(ConfigurationError, match="demo passwords"):
        validate_settings(production)


def test_production_hides_demo_accounts(settings, monkeypatch):
    for name in ("DEMO_CUSTOMER_PASSWORD", "DEMO_AGENT_PASSWORD", "DEMO_LEAD_PASSWORD"):
        monkeypatch.setenv(name, f"strong-{name.lower()}")
    app = create_app(
        replace(settings, app_env="production", secret_key="y" * 40, cookie_secure=True)
    )
    try:
        with TestClient(app) as client:
            assert client.get("/api/v1/help/config").json()["show_demo_accounts"] is False
    finally:
        app.state.engine.dispose()


# -- HTTP behavior -----------------------------------------------------------------------


def test_security_headers_on_every_response(client):
    response = client.get("/health")
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["Referrer-Policy"] == "no-referrer"
    assert "script-src 'self'" in response.headers["Content-Security-Policy"]
    assert "unsafe-inline" not in response.headers["Content-Security-Policy"]
    assert response.headers["X-Request-ID"]
    assert response.headers["Server-Timing"].startswith("app;dur=")


def test_api_responses_are_not_cached(client, customer_headers):
    response = client.get("/api/v1/conversations", headers=customer_headers)
    assert response.headers["Cache-Control"] == "no-store"


def test_docs_get_their_own_policy(client):
    response = client.get("/docs")
    assert response.status_code == 200
    assert "cdn.jsdelivr.net" in response.headers["Content-Security-Policy"]


def test_request_id_is_generated_by_the_server(client):
    # Client-supplied IDs are ignored so nobody can inject text into the logs.
    response = client.get("/health", headers={"X-Request-ID": "client-chosen-id"})
    assert response.headers["X-Request-ID"] != "client-chosen-id"
    assert len(response.headers["X-Request-ID"]) == 36


def test_unknown_route_and_wrong_method_use_the_error_format(client):
    assert_error(client.get("/api/v1/nope"), 404, "not_found")
    assert_error(client.delete("/api/v1/auth/me"), 405, "method_not_allowed")


def test_unexpected_errors_hide_details(app, monkeypatch):
    def explode(*args, **kwargs):
        raise RuntimeError("secret internal detail")

    monkeypatch.setattr("app.main.check_database", explode)
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/health")
    assert_error(response, 500, "internal_error")
    assert "secret" not in response.text


def test_web_ui_is_served(client):
    page = client.get("/")
    assert page.status_code == 200
    assert '<script type="module" src="/static/js/app.js">' in page.text
    # No inline scripts or styles: the strict Content Security Policy would block them.
    assert "<style" not in page.text and "onclick=" not in page.text
    for asset in ("js/app.js", "js/api.js", "js/chat.js", "js/agent.js", "css/app.css"):
        assert client.get(f"/static/{asset}").status_code == 200


def test_web_ui_never_uses_inner_html():
    from app.main import WEB_DIR

    for script in (WEB_DIR / "static" / "js").glob("*.js"):
        source = script.read_text(encoding="utf-8")
        assert ".innerHTML" not in source, script.name
        assert "localStorage." not in source, script.name


# -- Database migrations -----------------------------------------------------------------


def schema_drift(engine) -> list:
    with engine.connect() as connection:
        return compare_metadata(MigrationContext.configure(connection), Base.metadata)


def test_migrations_build_the_full_schema(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path / 'fresh.db'}")
    try:
        run_migrations(engine)
        assert schema_drift(engine) == []
        run_migrations(engine)  # running again is a no-op
    finally:
        engine.dispose()


def test_alpha_database_is_upgraded_and_keeps_its_data(tmp_path):
    """Build a database exactly like the Alpha release did, then upgrade it."""
    from alembic import command

    from app.database import alembic_config

    path = tmp_path / "alpha.db"
    engine = make_engine(f"sqlite:///{path}")
    try:
        with engine.begin() as connection:
            config = alembic_config(connection)
            command.upgrade(config, "0001_alpha_schema")
            connection.execute(text("DROP TABLE alembic_version"))  # the Alpha had no Alembic
            connection.execute(
                text(
                    "INSERT INTO users (id, email, password_hash, role, created_at) "
                    "VALUES ('u1', 'old@example.com', 'hash', 'customer', CURRENT_TIMESTAMP)"
                )
            )
        run_migrations(engine)
        assert schema_drift(engine) == []
        with make_session_factory(engine)() as session:
            user = session.get(User, "u1")
            assert user.email == "old@example.com"
            assert user.queues == []
        assert "refresh_tokens" in inspect(engine).get_table_names()
    finally:
        engine.dispose()


def test_migrations_can_be_rolled_back(tmp_path):
    from alembic import command

    from app.database import alembic_config

    engine = make_engine(f"sqlite:///{tmp_path / 'rollback.db'}")
    try:
        run_migrations(engine)
        with engine.begin() as connection:
            command.downgrade(alembic_config(connection), "0001_alpha_schema")
        assert "articles" not in inspect(engine).get_table_names()
    finally:
        engine.dispose()


@pytest.mark.skipif(not os.getenv("TEST_POSTGRES_URL"), reason="needs TEST_POSTGRES_URL")
def test_migrations_on_postgres():
    """CI runs this against a real PostgreSQL service (the production database)."""
    from alembic import command

    from app.database import alembic_config

    engine = make_engine(os.environ["TEST_POSTGRES_URL"])
    try:
        run_migrations(engine)
        assert schema_drift(engine) == []
        with engine.begin() as connection:
            command.downgrade(alembic_config(connection), "base")
        run_migrations(engine)
        assert schema_drift(engine) == []
    finally:
        engine.dispose()


def test_file_database_app_starts_and_imports_articles(settings, tmp_path):
    app = create_app(replace(settings, database_url=f"sqlite:///{tmp_path / 'app.db'}"))
    try:
        with app.state.session_factory() as session:
            assert session.scalar(select(Article).limit(1)) is not None
    finally:
        app.state.engine.dispose()
    with closing(sqlite3.connect(tmp_path / "app.db")) as connection:
        revision = connection.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    assert revision == "0002_release_1_0"


# -- Seed script -------------------------------------------------------------------------


def test_seed_creates_demo_accounts_once(monkeypatch):
    monkeypatch.setenv("DEMO_AGENT_PASSWORD", "agent-test-pass")
    engine = make_engine("sqlite://")
    init_db(engine)
    session = make_session_factory(engine)()
    try:
        created = seed_demo_users(session)
        assert len(created) == 4
        assert seed_demo_users(session) == []

        users = {user.email: user for user in session.scalars(select(User))}
        assert set(users) == {
            "customer@timberwickexample.com",
            "sam@timberwickexample.com",
            "agent@timberwickexample.com",
            "lead@timberwickexample.com",
        }
        agent = users["agent@timberwickexample.com"]
        assert agent.role == "agent" and agent.display_name == "Riley Chen"
        assert verify_password("agent-test-pass", agent.password_hash)
        assert users["lead@timberwickexample.com"].role == "admin"
    finally:
        session.close()
        engine.dispose()


def test_seed_upgrades_alpha_accounts():
    engine = make_engine("sqlite://")
    init_db(engine)
    session = make_session_factory(engine)()
    try:
        session.add(User(email="agent@timberwickexample.com", role="agent", password_hash="h"))
        session.commit()
        seed_demo_users(session)
        agent = session.scalar(select(User).where(User.email == "agent@timberwickexample.com"))
        assert agent.display_name == "Riley Chen"
        assert agent.queues == ["general", "orders", "returns", "products"]
    finally:
        session.close()
        engine.dispose()


def test_sample_conversations_go_through_the_real_service(app):
    with app.state.session_factory() as session:
        seed_demo_users(session)
    assert seed_sample_conversations(app) == 8
    with app.state.session_factory() as session:
        conversations = list(session.scalars(select(Conversation)))
        assert len(conversations) == 8
        assert any(c.status == "escalated" for c in conversations)


def test_seed_command_line(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'seeded.db'}")
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setattr(sys, "argv", ["app.seed", "--sample-data"])
    seed.main()
    first = capsys.readouterr().out
    assert "Created lead@timberwickexample.com" in first
    assert "Created 8 sample conversations." in first

    monkeypatch.setattr(sys, "argv", ["app.seed", "--sample-data-once"])
    seed.main()
    again = capsys.readouterr().out
    assert "Demo users already exist." in again
    assert "sample conversations" not in again  # already has conversations


# -- CRM adapter -------------------------------------------------------------------------


def test_crm_adapter_keeps_only_permitted_fields():
    crm = DemoCRMAdapter(
        {
            "Pat@Example.com": {
                "display_name": "Pat",
                "rewards": {"tier": "Trail", "points": "300"},
                "payment_card": "4111111111111111",
                "orders": [
                    {
                        "order_number": "TW-11111",
                        "status": "shipped",
                        "placed_on": "2026-11-01",
                        "shipping_address": "1 Secret Lane",
                        "items": ["Tent"],
                    }
                ],
            }
        }
    )
    profile = crm.get_profile(" pat@example.com ")
    assert profile.rewards.points == 300
    order = profile.find_order("tw-11111")
    assert order.items == ("Tent",)
    assert not hasattr(order, "shipping_address")
    assert "Secret" not in repr(profile) and "4111" not in repr(profile)
    assert profile.find_order("TW-00000") is None
    assert crm.get_profile("nobody@example.com") is None


def test_crm_adapter_handles_a_missing_file(tmp_path):
    assert DemoCRMAdapter.from_json(tmp_path / "missing.json").get_profile("a@b.c") is None
    demo = DemoCRMAdapter.from_json(DATA_DIR / "crm_demo.json")
    assert demo.get_profile("sam@timberwickexample.com").rewards is None
