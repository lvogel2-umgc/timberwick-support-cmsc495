"""
Author: Jacob Wills-Brennan

Shared test fixtures. Every test gets a fresh app backed by an in-memory SQLite database and
fixed test settings, so results never depend on a developer's .env file.
"""

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.models import User
from tests.helpers import PASSWORD, add_user, login, make_settings


@pytest.fixture
def settings() -> Settings:
    return make_settings()


@pytest.fixture
def app(settings):
    app = create_app(settings)
    yield app
    # Tests that never start the app still need their resources released.
    app.state.ai_executor.shutdown(wait=False)
    app.state.engine.dispose()


@pytest.fixture
def client(app):
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def make_user(app):
    def _make_user(
        email: str, role: str, queues: list[str] | None = None, name: str | None = None
    ) -> User:
        return add_user(app, email, role, queues, name)

    return _make_user


@pytest.fixture
def password() -> str:
    return PASSWORD


@pytest.fixture
def customer_headers(client, make_user):
    # The demo CRM has orders and rewards for this email.
    make_user("customer@timberwickexample.com", "customer", name="Alex Rivera")
    return login(client, "customer@timberwickexample.com")


@pytest.fixture
def other_customer_headers(client, make_user):
    make_user("other@timberwickexample.com", "customer")
    return login(client, "other@timberwickexample.com")


@pytest.fixture
def agent_headers(client, make_user):
    make_user("agent@timberwickexample.com", "agent", name="Riley Chen")
    return login(client, "agent@timberwickexample.com")


@pytest.fixture
def lead_headers(client, make_user):
    make_user("lead@timberwickexample.com", "admin", name="Jordan Brooks")
    return login(client, "lead@timberwickexample.com")
