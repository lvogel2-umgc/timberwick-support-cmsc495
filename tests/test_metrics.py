"""
Author: Jacob Wills-Brennan

Tests for the agent dashboard metrics.
"""

from tests.helpers import TICKETS_URL, assert_error, chat

METRICS_URL = "/api/v1/agent/metrics"


def test_metrics_on_an_empty_system(client, agent_headers):
    body = client.get(METRICS_URL, headers=agent_headers).json()
    assert body["conversations"] == 0
    assert body["automation_rate"] == 0.0
    assert body["helpful_rate"] is None
    assert body["latency_ms_p50"] is None
    assert body["approved_articles"] >= 30
    assert body["confidence_threshold"] == 0.60
    assert body["ai_mode"] == "extractive"


def test_metrics_reflect_activity(client, customer_headers, agent_headers):
    answered = chat(client, customer_headers, "Do you price match?")
    chat(client, customer_headers, "When will TW-10482 arrive?")
    handoff = chat(client, customer_headers, "I want to talk to a person")
    client.put(
        f"/api/v1/messages/{answered['message_id']}/feedback",
        json={"rating": "helpful"},
        headers=customer_headers,
    )
    client.post(
        f"{TICKETS_URL}/{handoff['ticket_id']}/messages",
        json={"text": "Hi!"},
        headers=agent_headers,
    )
    client.patch(
        f"{TICKETS_URL}/{handoff['ticket_id']}", json={"status": "resolved"}, headers=agent_headers
    )

    body = client.get(f"{METRICS_URL}?days=7", headers=agent_headers).json()
    assert body["period_days"] == 7
    assert body["conversations"] == 3
    assert body["customer_messages"] == 3
    assert body["agent_replies"] == 1
    assert body["escalations_by_reason"] == {"customer_requested_agent": 1}
    assert body["tickets_by_status"] == {"resolved": 1}
    assert body["replies_by_source"]["crm"] == 1
    assert body["replies_by_source"]["extractive"] == 1
    assert body["automation_rate"] == round(2 / 3, 4)
    assert body["helpful_rate"] == 1.0
    assert body["latency_ms_p50"] is not None
    assert body["median_resolution_minutes"] is not None


def test_metrics_need_an_agent(client, customer_headers, agent_headers):
    assert_error(client.get(METRICS_URL, headers=customer_headers), 403, "forbidden")
    assert_error(client.get(f"{METRICS_URL}?days=0", headers=agent_headers), 400, "invalid_input")
