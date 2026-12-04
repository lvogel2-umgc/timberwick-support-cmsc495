"""
Author: Luke Vogel

Tests for login, registration, refresh-token rotation, logout, password hashing, role checks,
and login rate limiting.
"""

from dataclasses import replace
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import auth
from app.auth import create_access_token, hash_password, verify_password
from app.config import RateLimit
from app.main import create_app
from tests.helpers import assert_error

LOGIN = "/api/v1/auth/login"
REFRESH = "/api/v1/auth/refresh"


def test_password_is_hashed_and_verifies():
    stored = hash_password("correct horse")
    assert "correct horse" not in stored
    assert verify_password("correct horse", stored)
    assert not verify_password("wrong", stored)
    assert not verify_password("anything", "not-a-valid-hash")


def test_login_returns_tokens_role_and_cookie(client, make_user, password):
    make_user("agent@timberwickexample.com", "agent", name="Riley Chen")
    response = client.post(
        LOGIN, json={"email": "agent@timberwickexample.com", "password": password}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["role"] == "agent"
    assert body["display_name"] == "Riley Chen"
    assert body["expires_in"] == 30 * 60
    assert body["access_token"] and body["refresh_token"]

    cookie = response.headers["set-cookie"]
    assert "tw_refresh=" in cookie
    assert "HttpOnly" in cookie
    assert "SameSite=strict" in cookie.replace("samesite", "SameSite")
    assert "Path=/api/v1/auth" in cookie


def test_login_with_wrong_password_fails(client, make_user):
    make_user("customer@timberwickexample.com", "customer")
    response = client.post(
        LOGIN, json={"email": "customer@timberwickexample.com", "password": "nope"}
    )
    assert_error(response, 401, "invalid_credentials")


def test_unknown_email_gets_same_error_as_wrong_password(client):
    response = client.post(LOGIN, json={"email": "nobody@timberwickexample.com", "password": "x"})
    assert_error(response, 401, "invalid_credentials")


def test_unknown_email_still_runs_a_password_check(client, monkeypatch):
    calls = []
    real_verify = auth.verify_password

    def counting_verify(password, stored_hash):
        calls.append(stored_hash)
        return real_verify(password, stored_hash)

    monkeypatch.setattr(auth, "verify_password", counting_verify)
    response = client.post(LOGIN, json={"email": "nobody@timberwickexample.com", "password": "x"})
    assert response.status_code == 401
    assert len(calls) == 1


def test_login_email_is_case_insensitive(client, make_user, password):
    make_user("customer@timberwickexample.com", "customer")
    response = client.post(
        LOGIN, json={"email": "  Customer@TimberwickExample.COM ", "password": password}
    )
    assert response.status_code == 200


def test_me_returns_the_profile(client, agent_headers):
    body = client.get("/api/v1/auth/me", headers=agent_headers).json()
    assert body["email"] == "agent@timberwickexample.com"
    assert body["role"] == "agent"
    assert body["queues"] == ["general", "orders", "returns", "products"]


def test_admin_sees_every_queue(client, lead_headers):
    body = client.get("/api/v1/auth/me", headers=lead_headers).json()
    assert body["queues"] == ["general", "orders", "returns", "products", "accounts"]


# -- Registration ------------------------------------------------------------------------


def test_customer_can_register_and_is_signed_in(client):
    response = client.post(
        "/api/v1/auth/register",
        json={"email": "New@Example.com", "password": "long-enough-pw", "display_name": "Pat"},
    )
    assert response.status_code == 201
    token = response.json()["access_token"]
    me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}).json()
    assert me == {
        "user_id": me["user_id"],
        "email": "new@example.com",
        "role": "customer",
        "display_name": "Pat",
        "queues": [],
    }


def test_register_rejects_duplicate_email(client, make_user):
    make_user("taken@example.com", "customer")
    response = client.post(
        "/api/v1/auth/register",
        json={"email": "taken@example.com", "password": "long-enough-pw", "display_name": "Pat"},
    )
    assert_error(response, 409, "email_taken")


@pytest.mark.parametrize(
    "body",
    [
        {"email": "a@example.com", "password": "short", "display_name": "Pat"},
        {"email": "not-an-email", "password": "long-enough-pw", "display_name": "Pat"},
        {"email": "a@example.com", "password": "long-enough-pw", "display_name": ""},
        {
            "email": "a@example.com",
            "password": "long-enough-pw",
            "display_name": "P",
            "role": "admin",
        },
    ],
)
def test_register_validates_input(client, body):
    assert_error(client.post("/api/v1/auth/register", json=body), 400, "invalid_input")


# -- Refresh tokens ----------------------------------------------------------------------


def test_refresh_with_cookie_rotates_tokens(client, make_user, password):
    make_user("customer@timberwickexample.com", "customer")
    first = client.post(
        LOGIN, json={"email": "customer@timberwickexample.com", "password": password}
    ).json()

    refreshed = client.post(REFRESH)  # the TestClient sends the cookie it was given
    assert refreshed.status_code == 200
    body = refreshed.json()
    assert body["refresh_token"] != first["refresh_token"]
    me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert me.status_code == 200


def test_reused_refresh_token_revokes_every_session(client, make_user, password):
    make_user("customer@timberwickexample.com", "customer")
    original = client.post(
        LOGIN, json={"email": "customer@timberwickexample.com", "password": password}
    ).json()["refresh_token"]
    client.cookies.clear()

    rotated = client.post(REFRESH, json={"refresh_token": original}).json()["refresh_token"]
    # The old token comes back (someone copied it): reject it and end all sessions.
    assert_error(client.post(REFRESH, json={"refresh_token": original}), 401, "unauthenticated")
    assert client.post(REFRESH, json={"refresh_token": rotated}).status_code == 401


def test_refresh_requires_a_token(client):
    assert_error(client.post(REFRESH), 401, "unauthenticated")
    assert_error(client.post(REFRESH, json={"refresh_token": "made-up"}), 401, "unauthenticated")


def test_logout_revokes_the_refresh_token(client, make_user, password):
    make_user("customer@timberwickexample.com", "customer")
    token = client.post(
        LOGIN, json={"email": "customer@timberwickexample.com", "password": password}
    ).json()["refresh_token"]

    response = client.post("/api/v1/auth/logout")
    assert response.status_code == 204
    assert (
        'tw_refresh=""' in response.headers["set-cookie"]
        or "Max-Age=0" in response.headers["set-cookie"]
    )
    assert client.post(REFRESH, json={"refresh_token": token}).status_code == 401
    # Logging out twice is harmless.
    assert client.post("/api/v1/auth/logout").status_code == 204


def test_refresh_token_cannot_be_used_as_access_token(client, make_user, password):
    make_user("customer@timberwickexample.com", "customer")
    refresh = client.post(
        LOGIN, json={"email": "customer@timberwickexample.com", "password": password}
    ).json()["refresh_token"]
    response = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {refresh}"})
    assert_error(response, 401, "unauthenticated")


# -- Access tokens and roles -------------------------------------------------------------


def test_missing_token_is_rejected(client):
    assert_error(client.get("/api/v1/agent/tickets"), 401, "unauthenticated")


def test_invalid_token_is_rejected(client):
    response = client.get(
        "/api/v1/agent/tickets", headers={"Authorization": "Bearer not.a.real.token"}
    )
    assert_error(response, 401, "unauthenticated")


def test_expired_token_is_rejected(app, client, make_user):
    user = make_user("agent@timberwickexample.com", "agent")
    token = create_access_token(
        SimpleNamespace(id=user.id, role=user.role), app.state.settings.secret_key, minutes=-1
    )
    response = client.get("/api/v1/agent/tickets", headers={"Authorization": f"Bearer {token}"})
    assert_error(response, 401, "token_expired")


def test_token_for_deleted_user_is_rejected(app, client):
    token = create_access_token(
        SimpleNamespace(id="no-such-user", role="agent"), app.state.settings.secret_key, 5
    )
    response = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert_error(response, 401, "unauthenticated")


def test_customer_cannot_use_agent_endpoints(client, customer_headers):
    assert_error(client.get("/api/v1/agent/tickets", headers=customer_headers), 403, "forbidden")


def test_agent_cannot_send_chat_messages(client, agent_headers):
    response = client.post("/api/v1/chat/messages", json={"message": "hi"}, headers=agent_headers)
    assert_error(response, 403, "forbidden")


# -- Rate limiting -----------------------------------------------------------------------


def test_login_is_rate_limited(settings, make_user):
    app = create_app(replace(settings, login_rate_limit=RateLimit(3, 60)))
    try:
        with TestClient(app) as client:
            body = {"email": "nobody@example.com", "password": "wrong"}
            for _ in range(3):
                assert client.post(LOGIN, json=body).status_code == 401
            limited = client.post(LOGIN, json=body)
            assert_error(limited, 429, "rate_limited")
            assert int(limited.headers["Retry-After"]) >= 1
    finally:
        app.state.engine.dispose()


def test_rate_limiter_window_slides():
    from app.errors import RateLimitedError
    from app.rate_limit import RateLimiter

    now = [0.0]
    limiter = RateLimiter(clock=lambda: now[0])
    rule = RateLimit(2, 10)
    limiter.check("k", rule)
    limiter.check("k", rule)
    with pytest.raises(RateLimitedError):
        limiter.check("k", rule)
    now[0] = 10.5
    limiter.check("k", rule)  # the oldest attempts left the window
    limiter.reset()
    limiter.check("k", rule)


def test_docs_show_real_error_responses(app):
    paths = app.openapi()["paths"]
    chat = paths["/api/v1/chat/messages"]["post"]["responses"]
    assert "400" in chat and "401" in chat and "429" in chat
    assert all("422" not in op["responses"] for path in paths.values() for op in path.values())
