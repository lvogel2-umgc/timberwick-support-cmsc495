"""
Author: Jacob Wills-Brennan

Helpers shared by the API tests.
"""

from dataclasses import replace

from fastapi.testclient import TestClient

from app.auth import hash_password
from app.config import DATA_DIR, Settings
from app.models import TICKET_QUEUES, User

PASSWORD = "test-password-123"
CHAT_URL = "/api/v1/chat/messages"
TICKETS_URL = "/api/v1/agent/tickets"
ARTICLES_URL = "/api/v1/agent/articles"
AGENT_QUEUES = ["general", "orders", "returns", "products"]


def make_settings(**overrides) -> Settings:
    settings = Settings(
        app_env="test",
        database_url="sqlite://",
        secret_key="test-secret-key-that-is-long-enough-1234",
        token_minutes=30,
        confidence_threshold=0.60,
        knowledge_base_path=DATA_DIR / "knowledge_base.json",
        ai_reply_mode="extractive",
    )
    return replace(settings, **overrides)


def add_user(app, email: str, role: str, queues: list[str] | None = None, name: str | None = None):
    """Create a user directly in the app's database. Staff default to the usual queues."""
    if queues is None:
        queues = {"customer": [], "admin": list(TICKET_QUEUES)}.get(role, AGENT_QUEUES)
    with app.state.session_factory() as session:
        user = User(
            email=email,
            role=role,
            display_name=name or email.split("@")[0].title(),
            queues=queues,
            password_hash=hash_password(PASSWORD),
        )
        session.add(user)
        session.commit()
        return user


def login(client: TestClient, email: str) -> dict[str, str]:
    response = client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def chat(client: TestClient, headers: dict, message: str, conversation_id: str | None = None):
    body = {"message": message}
    if conversation_id:
        body["conversation_id"] = conversation_id
    response = client.post(CHAT_URL, json=body, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def assert_error(response, status_code: int, code: str) -> None:
    """Every error uses the same JSON shape with a request ID that matches the header."""
    assert response.status_code == status_code, response.text
    error = response.json()["error"]
    assert error["code"] == code
    assert error["message"]
    assert error["request_id"] == response.headers["X-Request-ID"]
