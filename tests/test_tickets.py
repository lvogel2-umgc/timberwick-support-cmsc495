"""
Author: Jacob Wills-Brennan

Tests for ticket creation through escalation and the agent ticket endpoints: queues,
priorities, claiming, replying, transferring, and resolving.
"""

import uuid

import pytest

from tests.helpers import TICKETS_URL, assert_error, chat, login


def escalate(client, headers, conversation_id=None, message="I want to talk to a real person"):
    return chat(client, headers, message, conversation_id)


def test_escalation_creates_open_ticket(client, customer_headers, agent_headers):
    result = escalate(client, customer_headers)
    assert result["escalated"] is True
    assert result["ticket_id"][:8].upper() in result["reply"]

    items = client.get(TICKETS_URL, headers=agent_headers).json()["items"]
    assert len(items) == 1
    ticket = items[0]
    assert ticket["ticket_id"] == result["ticket_id"]
    assert ticket["conversation_id"] == result["conversation_id"]
    assert ticket["status"] == "open"
    assert ticket["reason"] == "customer_requested_agent"
    assert ticket["queue"] == "general"
    assert ticket["priority"] == "normal"
    assert ticket["customer"]["email"] == "customer@timberwickexample.com"
    assert ticket["created_at"].endswith("+00:00")


def test_repeat_escalation_reuses_the_same_ticket(client, customer_headers, agent_headers):
    first = escalate(client, customer_headers)
    second = escalate(client, customer_headers, first["conversation_id"])
    assert first["ticket_id"] == second["ticket_id"]
    assert len(client.get(TICKETS_URL, headers=agent_headers).json()["items"]) == 1


def test_frustration_raises_priority(client, customer_headers, agent_headers):
    escalate(client, customer_headers, message="This is unacceptable, get me a human")
    ticket = client.get(TICKETS_URL, headers=agent_headers).json()["items"][0]
    assert ticket["priority"] == "high"


def test_agents_only_see_their_queues(client, make_user, customer_headers, lead_headers):
    make_user("returns@timberwickexample.com", "agent", queues=["returns"])
    returns_agent = login(client, "returns@timberwickexample.com")
    escalate(client, customer_headers, message="Please change the password on my account")
    escalate(client, customer_headers, message="Do you sell kayaks?")

    assert client.get(TICKETS_URL, headers=returns_agent).json()["items"] == []
    queues = {t["queue"] for t in client.get(TICKETS_URL, headers=lead_headers).json()["items"]}
    assert "accounts" in queues

    filtered = client.get(f"{TICKETS_URL}?queue=accounts", headers=lead_headers).json()["items"]
    assert [t["queue"] for t in filtered] == ["accounts"]


def test_agent_cannot_open_a_ticket_outside_their_queues(client, customer_headers, agent_headers):
    ticket_id = escalate(client, customer_headers, message="Delete my account please")["ticket_id"]
    assert_error(client.get(f"{TICKETS_URL}/{ticket_id}", headers=agent_headers), 403, "forbidden")


def test_ticket_detail_includes_conversation_and_crm_profile(
    client, customer_headers, agent_headers
):
    ticket_id = escalate(client, customer_headers)["ticket_id"]
    detail = client.get(f"{TICKETS_URL}/{ticket_id}", headers=agent_headers).json()
    assert detail["ticket"]["ticket_id"] == ticket_id
    assert detail["conversation"]["messages"][0]["text"] == "I want to talk to a real person"
    profile = detail["customer_profile"]
    assert profile["rewards_points"] == 1240
    assert {o["order_number"] for o in profile["orders"]} >= {"TW-10482", "TW-10517"}
    # Only permitted CRM fields reach the agent console.
    assert set(profile["orders"][0]) == {
        "order_number",
        "status",
        "placed_on",
        "carrier",
        "tracking_number",
        "estimated_delivery",
        "items",
    }


def test_customer_without_crm_record_has_no_profile(client, other_customer_headers, agent_headers):
    ticket_id = escalate(client, other_customer_headers)["ticket_id"]
    detail = client.get(f"{TICKETS_URL}/{ticket_id}", headers=agent_headers).json()
    assert detail["customer_profile"] is None


def test_agent_assigns_then_resolves_ticket(client, customer_headers, agent_headers):
    ticket_id = escalate(client, customer_headers)["ticket_id"]

    assigned = client.patch(
        f"{TICKETS_URL}/{ticket_id}", json={"status": "assigned"}, headers=agent_headers
    )
    assert assigned.status_code == 200
    assert assigned.json()["status"] == "assigned"
    assert assigned.json()["assigned_agent_name"] == "Riley Chen"

    released = client.patch(
        f"{TICKETS_URL}/{ticket_id}", json={"status": "open"}, headers=agent_headers
    ).json()
    assert released["assigned_agent_id"] is None

    resolved = client.patch(
        f"{TICKETS_URL}/{ticket_id}", json={"status": "resolved"}, headers=agent_headers
    ).json()
    assert resolved["status"] == "resolved"
    assert resolved["resolved_at"] is not None


def test_reply_claims_ticket_and_resolved_ticket_rejects_replies(
    client, customer_headers, agent_headers
):
    ticket_id = escalate(client, customer_headers)["ticket_id"]
    url = f"{TICKETS_URL}/{ticket_id}/messages"
    message = client.post(url, json={"text": "Happy to help!"}, headers=agent_headers).json()
    assert message["role"] == "agent"

    ticket = client.get(f"{TICKETS_URL}/{ticket_id}", headers=agent_headers).json()["ticket"]
    assert ticket["status"] == "assigned"

    client.patch(f"{TICKETS_URL}/{ticket_id}", json={"status": "resolved"}, headers=agent_headers)
    assert_error(
        client.post(url, json={"text": "One more"}, headers=agent_headers),
        409,
        "invalid_transition",
    )
    assert_error(client.post(url, json={"text": ""}, headers=agent_headers), 400, "invalid_input")


def test_transfer_to_another_queue(client, customer_headers, lead_headers, agent_headers):
    ticket_id = escalate(client, customer_headers)["ticket_id"]
    url = f"{TICKETS_URL}/{ticket_id}"

    # A transfer must leave the ticket open so the new queue can claim it.
    bad = client.patch(url, json={"status": "assigned", "queue": "accounts"}, headers=lead_headers)
    assert_error(bad, 400, "invalid_input")

    moved = client.patch(url, json={"status": "open", "queue": "accounts"}, headers=lead_headers)
    assert moved.json()["queue"] == "accounts"
    # The agent does not work the accounts queue, so the ticket left their list.
    assert client.get(TICKETS_URL, headers=agent_headers).json()["items"] == []


def test_resolved_ticket_cannot_be_reopened(client, customer_headers, agent_headers):
    ticket_id = escalate(client, customer_headers)["ticket_id"]
    client.patch(f"{TICKETS_URL}/{ticket_id}", json={"status": "resolved"}, headers=agent_headers)

    response = client.patch(
        f"{TICKETS_URL}/{ticket_id}", json={"status": "open"}, headers=agent_headers
    )
    assert_error(response, 400, "invalid_transition")


def test_cannot_assign_ticket_to_a_customer(client, make_user, customer_headers, agent_headers):
    customer = make_user("someone@timberwickexample.com", "customer")
    ticket_id = escalate(client, customer_headers)["ticket_id"]
    response = client.patch(
        f"{TICKETS_URL}/{ticket_id}",
        json={"status": "assigned", "assigned_agent_id": customer.id},
        headers=agent_headers,
    )
    assert_error(response, 400, "invalid_input")


def test_cannot_assign_to_agent_outside_the_queue(
    client, make_user, customer_headers, lead_headers
):
    other = make_user("returns@timberwickexample.com", "agent", queues=["returns"])
    ticket_id = escalate(client, customer_headers)["ticket_id"]  # general queue
    response = client.patch(
        f"{TICKETS_URL}/{ticket_id}",
        json={"status": "assigned", "assigned_agent_id": other.id},
        headers=lead_headers,
    )
    assert_error(response, 400, "invalid_input")


def test_filter_tickets_by_status(client, customer_headers, other_customer_headers, agent_headers):
    first = escalate(client, customer_headers)["ticket_id"]
    escalate(client, other_customer_headers)
    client.patch(f"{TICKETS_URL}/{first}", json={"status": "resolved"}, headers=agent_headers)

    open_items = client.get(f"{TICKETS_URL}?status=open", headers=agent_headers).json()["items"]
    resolved = client.get(f"{TICKETS_URL}?status=resolved", headers=agent_headers).json()["items"]
    assert len(open_items) == 1
    assert [item["ticket_id"] for item in resolved] == [first]


def test_unknown_ticket_returns_404(client, agent_headers):
    response = client.patch(
        f"{TICKETS_URL}/{uuid.uuid4()}", json={"status": "resolved"}, headers=agent_headers
    )
    assert_error(response, 404, "not_found")
    assert_error(
        client.get(f"{TICKETS_URL}/{uuid.uuid4()}", headers=agent_headers), 404, "not_found"
    )


@pytest.mark.parametrize("query", ["?limit=0", "?limit=101", "?status=closed", "?queue=billing"])
def test_invalid_ticket_queries_are_rejected(client, agent_headers, query):
    assert_error(client.get(f"{TICKETS_URL}{query}", headers=agent_headers), 400, "invalid_input")
