"""
Authors: Jacob Wills-Brennan, Luke Vogel, Belqis Wahidi

End-to-end tests that run the full flow through every module: login, chat, AI answer,
escalation to a ticket, agent reply, and resolution. Also covers input validation, access
control, request de-duplication, AI failure handling, feedback, and response time.
"""

import time
import uuid
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from app.config import RateLimit
from app.main import create_app
from tests.helpers import CHAT_URL, TICKETS_URL, add_user, assert_error, chat, login


def test_health_check_reports_version_and_ai(client):
    body = client.get("/health").json()
    assert body["status"] == "ok"
    assert body["version"] == "1.0.0"
    assert body["database"] == "ok"
    assert body["ai_mode"] == "extractive"
    assert body["approved_articles"] >= 30


def test_health_check_reports_database_outage(app, client, monkeypatch):
    monkeypatch.setattr("app.main.check_database", lambda engine: False)
    response = client.get("/health")
    assert response.status_code == 503
    assert response.json()["database"] == "unavailable"


def test_full_customer_and_agent_flow(client, customer_headers, agent_headers):
    # 1. Customer asks a question the knowledge base can answer, with a citation.
    answer = chat(client, customer_headers, "How long do refunds take?")
    assert answer["escalated"] is False
    assert answer["ticket_id"] is None
    assert answer["citations"][0]["title"] == "Refund timing"
    assert answer["generated_by"] == "extractive"
    assert "business days" in answer["reply"]
    conversation_id = answer["conversation_id"]

    # 2. Same conversation: the customer asks for a person.
    handoff = chat(client, customer_headers, "I'd like to talk to a human", conversation_id)
    assert handoff["conversation_id"] == conversation_id
    assert handoff["escalated"] is True
    ticket_id = handoff["ticket_id"]

    # 3. While the ticket is open, new messages wait for the agent instead of the AI.
    waiting = chat(client, customer_headers, "Are you there?", conversation_id)
    assert waiting["awaiting_agent"] is True
    assert waiting["ticket_id"] == ticket_id

    # 4. The agent sees the ticket, reads the conversation, and replies (claiming it).
    tickets = client.get(TICKETS_URL, headers=agent_headers).json()["items"]
    assert tickets[0]["ticket_id"] == ticket_id
    assert tickets[0]["customer"]["display_name"] == "Alex Rivera"
    detail = client.get(f"{TICKETS_URL}/{ticket_id}", headers=agent_headers).json()
    assert len(detail["conversation"]["messages"]) == 6
    assert detail["customer_profile"]["rewards_tier"] == "Summit"
    reply = client.post(
        f"{TICKETS_URL}/{ticket_id}/messages",
        json={"text": "Hi Alex, refunds take 5 to 7 business days."},
        headers=agent_headers,
    )
    assert reply.status_code == 201
    assert reply.json()["author_name"] == "Riley Chen"

    # 5. The customer sees the agent's reply in their conversation.
    history = client.get(f"/api/v1/conversations/{conversation_id}", headers=customer_headers)
    body = history.json()
    assert body["status"] == "escalated"
    assert body["ticket_status"] == "assigned"
    assert [m["role"] for m in body["messages"]] == [
        "customer",
        "assistant",
        "customer",
        "assistant",
        "customer",
        "assistant",
        "agent",
    ]

    # 6. The agent resolves the ticket; the customer is told and the AI takes over again.
    resolved = client.patch(
        f"{TICKETS_URL}/{ticket_id}", json={"status": "resolved"}, headers=agent_headers
    )
    assert resolved.json()["status"] == "resolved"
    after = chat(client, customer_headers, "Do you price match?", conversation_id)
    assert after["escalated"] is False
    final = client.get(f"/api/v1/conversations/{conversation_id}", headers=customer_headers)
    texts = [m["text"] for m in final.json()["messages"]]
    assert any("resolved" in text for text in texts)
    assert final.json()["status"] == "open"


def test_personal_order_answer_from_crm(client, customer_headers):
    body = chat(client, customer_headers, "When will TW-10482 arrive?")
    assert body["generated_by"] == "crm"
    assert "1Z999AA10123456784" in body["reply"]


def test_follow_up_uses_conversation_context(client, customer_headers):
    first = chat(client, customer_headers, "What is your return policy?")
    follow_up = chat(client, customer_headers, "what about used gear?", first["conversation_id"])
    assert follow_up["escalated"] is False
    assert follow_up["citations"][0]["title"] == "Return policy"


def test_talk_to_a_person_button(client, customer_headers, agent_headers):
    first = chat(client, customer_headers, "How do I start a return?")
    url = f"/api/v1/conversations/{first['conversation_id']}/escalate"
    escalated = client.post(url, json={}, headers=customer_headers)
    assert escalated.status_code == 200
    body = escalated.json()
    assert body["escalated"] is True
    assert body["ticket_id"][:8].upper() in body["reply"]

    ticket = client.get(TICKETS_URL, headers=agent_headers).json()["items"][0]
    assert ticket["reason"] == "customer_requested_agent"
    assert ticket["queue"] == "returns"  # routed by what the customer asked about

    again = client.post(url, json={}, headers=customer_headers).json()
    assert again["ticket_id"] == body["ticket_id"]


def test_conversation_list(client, customer_headers, other_customer_headers):
    chat(client, customer_headers, "Do you price match?")
    chat(client, customer_headers, "What are your store hours?")
    chat(client, other_customer_headers, "Do you rent tents?")

    items = client.get("/api/v1/conversations", headers=customer_headers).json()["items"]
    assert [item["title"] for item in items] == [
        "What are your store hours?",
        "Do you price match?",
    ]
    assert items[0]["last_message"]


def test_agents_have_no_conversation_list(client, agent_headers):
    assert_error(client.get("/api/v1/conversations", headers=agent_headers), 403, "forbidden")


def test_customer_cannot_read_another_customers_conversation(
    client, customer_headers, other_customer_headers
):
    first = chat(client, customer_headers, "What are your store hours?")
    url = f"/api/v1/conversations/{first['conversation_id']}"
    assert client.get(url, headers=other_customer_headers).status_code == 403

    reply = client.post(
        CHAT_URL,
        json={"conversation_id": first["conversation_id"], "message": "hi"},
        headers=other_customer_headers,
    )
    assert reply.status_code == 403


def test_agent_reads_conversation_only_through_their_queues(client, make_user, customer_headers):
    make_user("orders-only@timberwickexample.com", "agent", queues=["orders"])
    orders_agent = login(client, "orders-only@timberwickexample.com")
    answered = chat(client, customer_headers, "Do you price match?")
    url = f"/api/v1/conversations/{answered['conversation_id']}"
    # No ticket at all: agents cannot browse customer conversations.
    assert client.get(url, headers=orders_agent).status_code == 403

    account = chat(client, customer_headers, "Please change the email on my account")
    # The ticket is in the accounts queue, which this agent does not work.
    url = f"/api/v1/conversations/{account['conversation_id']}"
    assert client.get(url, headers=orders_agent).status_code == 403


def test_unknown_conversation_returns_404(client, customer_headers):
    response = client.get(f"/api/v1/conversations/{uuid.uuid4()}", headers=customer_headers)
    assert_error(response, 404, "not_found")


@pytest.mark.parametrize(
    "body",
    [
        {"message": ""},
        {"message": "   "},
        {"message": "x" * 2001},
        {},
        {"message": "hi", "user_id": "someone-else"},
        {"message": "hi", "conversation_id": "not-a-uuid"},
        {"message": "hi", "client_request_id": "not-a-uuid"},
    ],
)
def test_invalid_chat_input_is_rejected(client, customer_headers, body):
    assert_error(client.post(CHAT_URL, json=body, headers=customer_headers), 400, "invalid_input")


def test_retried_request_is_not_stored_twice(client, customer_headers):
    request_id = str(uuid.uuid4())
    body = {"message": "Do you price match?", "client_request_id": request_id}
    first = client.post(CHAT_URL, json=body, headers=customer_headers).json()
    second = client.post(CHAT_URL, json=body, headers=customer_headers).json()
    assert first == second

    history = client.get(
        f"/api/v1/conversations/{first['conversation_id']}", headers=customer_headers
    ).json()
    assert len(history["messages"]) == 2


def test_request_id_from_another_customer_is_rejected(
    client, customer_headers, other_customer_headers
):
    body = {"message": "Do you price match?", "client_request_id": str(uuid.uuid4())}
    client.post(CHAT_URL, json=body, headers=customer_headers)
    assert_error(client.post(CHAT_URL, json=body, headers=other_customer_headers), 409, "conflict")


def test_ai_failure_gives_fallback_reply_and_ticket(app, client, customer_headers, monkeypatch):
    def broken_respond(*args, **kwargs):
        raise RuntimeError("model unavailable")

    monkeypatch.setattr(app.state.orchestrator, "respond", broken_respond)
    response = client.post(
        CHAT_URL, json={"message": "Do you rent tents?"}, headers=customer_headers
    )
    assert response.status_code == 200
    body = response.json()
    assert body["escalated"] is True
    assert body["ticket_id"] is not None
    assert "trouble" in body["reply"]


def test_ai_timeout_gives_fallback_reply(settings, monkeypatch):
    app = create_app(replace(settings, ai_timeout_seconds=0.05))
    try:
        with TestClient(app) as client:
            add_user(app, "slow@example.com", "customer")
            headers = login(client, "slow@example.com")
            real = app.state.orchestrator.respond

            def slow(*args, **kwargs):
                time.sleep(0.3)
                return real(*args, **kwargs)

            monkeypatch.setattr(app.state.orchestrator, "respond", slow)
            body = chat(client, headers, "Do you price match?")
            assert body["escalated"] is True
            assert "trouble" in body["reply"]
    finally:
        app.state.engine.dispose()


def test_chat_is_rate_limited(settings):
    app = create_app(replace(settings, chat_rate_limit=RateLimit(2, 60)))
    try:
        with TestClient(app) as client:
            add_user(app, "fast@example.com", "customer")
            headers = login(client, "fast@example.com")
            chat(client, headers, "Do you price match?")
            chat(client, headers, "Do you price match?")
            limited = client.post(CHAT_URL, json={"message": "hi"}, headers=headers)
            assert_error(limited, 429, "rate_limited")
    finally:
        app.state.engine.dispose()


# -- Feedback ----------------------------------------------------------------------------


def test_customer_rates_an_answer(client, customer_headers):
    answer = chat(client, customer_headers, "Do you price match?")
    url = f"/api/v1/messages/{answer['message_id']}/feedback"
    rated = client.put(url, json={"rating": "helpful"}, headers=customer_headers)
    assert rated.status_code == 200
    changed = client.put(
        url, json={"rating": "not_helpful", "comment": " too vague "}, headers=customer_headers
    ).json()
    assert changed == {
        "message_id": answer["message_id"],
        "rating": "not_helpful",
        "comment": "too vague",
    }

    history = client.get(
        f"/api/v1/conversations/{answer['conversation_id']}", headers=customer_headers
    ).json()
    assert history["messages"][1]["feedback"] == "not_helpful"


def test_feedback_rules(client, customer_headers, other_customer_headers, agent_headers):
    answer = chat(client, customer_headers, "Do you price match?")
    url = f"/api/v1/messages/{answer['message_id']}/feedback"
    assert_error(
        client.put(url, json={"rating": "helpful"}, headers=other_customer_headers),
        403,
        "forbidden",
    )
    assert_error(
        client.put(url, json={"rating": "helpful"}, headers=agent_headers), 403, "forbidden"
    )
    assert_error(
        client.put(url, json={"rating": "great"}, headers=customer_headers), 400, "invalid_input"
    )

    history = client.get(
        f"/api/v1/conversations/{answer['conversation_id']}", headers=customer_headers
    ).json()
    own_message = history["messages"][0]["message_id"]
    response = client.put(
        f"/api/v1/messages/{own_message}/feedback",
        json={"rating": "helpful"},
        headers=customer_headers,
    )
    assert_error(response, 400, "invalid_input")
    missing = client.put(
        f"/api/v1/messages/{uuid.uuid4()}/feedback",
        json={"rating": "helpful"},
        headers=customer_headers,
    )
    assert_error(missing, 404, "not_found")


# -- Performance -------------------------------------------------------------------------


def test_chat_response_time_is_under_one_second(client, customer_headers):
    start = time.perf_counter()
    response = client.post(
        CHAT_URL, json={"message": "Do you price match?"}, headers=customer_headers
    )
    elapsed = time.perf_counter() - start
    assert response.status_code == 200
    assert elapsed < 1.0
