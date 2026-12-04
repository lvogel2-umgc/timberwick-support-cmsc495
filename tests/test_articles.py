"""
Author: Belqis Wahidi

Tests for knowledge base management: drafts, the two-person approval rule, edits that replace
approved articles, archiving, the public help center, and live reload of the AI index.
"""

from tests.helpers import ARTICLES_URL, assert_error, chat, login

NEW_ARTICLE = {
    "title": "Kayak rentals",
    "body": "Kayaks can be rented by the day at our lakeside stores for $45 including a paddle.",
    "category": "products",
    "questions": ["Do you rent kayaks?", "Can I rent a kayak for the day?"],
}


def article_by_title(client, headers, title, status="approved"):
    items = client.get(f"{ARTICLES_URL}?status={status}", headers=headers).json()["items"]
    return next(item for item in items if item["title"] == title)


def test_knowledge_base_is_imported_on_first_start(client, agent_headers):
    items = client.get(f"{ARTICLES_URL}?status=approved", headers=agent_headers).json()["items"]
    assert len(items) >= 30
    assert all(item["status"] == "approved" for item in items)


def test_draft_needs_a_second_person_to_approve(
    client, customer_headers, agent_headers, lead_headers
):
    # Before: the assistant cannot answer, so the customer is handed off.
    assert chat(client, customer_headers, "Can I rent a kayak for the day?")["escalated"] is True

    draft = client.post(ARTICLES_URL, json=NEW_ARTICLE, headers=agent_headers)
    assert draft.status_code == 201
    draft = draft.json()
    assert draft["status"] == "draft"
    assert draft["created_by_name"] == "Riley Chen"

    # Drafts are invisible to the assistant and the help center.
    help_titles = [a["title"] for a in client.get("/api/v1/help/articles").json()["items"]]
    assert "Kayak rentals" not in help_titles

    # Agents cannot approve; leads can (but not their own drafts).
    url = f"{ARTICLES_URL}/{draft['article_id']}/approve"
    assert_error(client.post(url, headers=agent_headers), 403, "forbidden")
    approved = client.post(url, headers=lead_headers).json()
    assert approved["status"] == "approved"
    assert approved["approved_by_name"] == "Jordan Brooks"

    # After: the assistant answers right away from the new article.
    answer = chat(client, customer_headers, "Can I rent a kayak for the day?")
    assert answer["escalated"] is False
    assert answer["citations"][0]["title"] == "Kayak rentals"


def test_lead_cannot_approve_their_own_draft(client, make_user, lead_headers):
    draft = client.post(ARTICLES_URL, json=NEW_ARTICLE, headers=lead_headers).json()
    url = f"{ARTICLES_URL}/{draft['article_id']}/approve"
    assert_error(client.post(url, headers=lead_headers), 403, "forbidden")

    make_user("lead2@timberwickexample.com", "admin")
    second_lead = login(client, "lead2@timberwickexample.com")
    assert client.post(url, headers=second_lead).json()["status"] == "approved"


def test_editing_an_approved_article_creates_a_replacement_draft(
    client, agent_headers, lead_headers
):
    original = article_by_title(client, agent_headers, "Price match policy")
    url = f"{ARTICLES_URL}/{original['article_id']}"
    new_body = "We match identical in-stock items from major outdoor retailers within 30 days."
    draft = client.patch(url, json={"body": new_body}, headers=agent_headers).json()
    assert draft["status"] == "draft"
    assert draft["supersedes_id"] == original["article_id"]
    assert draft["title"] == "Price match policy"

    # Only one pending edit per article.
    duplicate = client.patch(url, json={"body": new_body + " Really."}, headers=agent_headers)
    assert_error(duplicate, 409, "pending_edit_exists")

    client.post(f"{ARTICLES_URL}/{draft['article_id']}/approve", headers=lead_headers)
    current = article_by_title(client, agent_headers, "Price match policy")
    assert current["article_id"] == draft["article_id"]
    assert current["body"] == new_body
    archived = article_by_title(client, agent_headers, "Price match policy", status="archived")
    assert archived["article_id"] == original["article_id"]


def test_draft_editing_permissions(client, make_user, agent_headers, lead_headers):
    draft = client.post(ARTICLES_URL, json=NEW_ARTICLE, headers=agent_headers).json()
    url = f"{ARTICLES_URL}/{draft['article_id']}"

    edited = client.patch(url, json={"title": "Kayak and canoe rentals"}, headers=agent_headers)
    assert edited.json()["title"] == "Kayak and canoe rentals"
    assert client.patch(url, json={"category": "general"}, headers=lead_headers).status_code == 200

    make_user("agent2@timberwickexample.com", "agent")
    other_agent = login(client, "agent2@timberwickexample.com")
    assert_error(
        client.patch(url, json={"title": "Mine now"}, headers=other_agent), 403, "forbidden"
    )


def test_archive_rules(client, agent_headers, lead_headers):
    draft = client.post(ARTICLES_URL, json=NEW_ARTICLE, headers=agent_headers).json()
    url = f"{ARTICLES_URL}/{draft['article_id']}"

    assert_error(client.post(f"{url}/archive", headers=agent_headers), 403, "forbidden")
    archived = client.post(f"{url}/archive", headers=lead_headers).json()
    assert archived["status"] == "archived"
    assert_error(client.post(f"{url}/archive", headers=lead_headers), 409, "invalid_transition")
    assert_error(
        client.patch(url, json={"title": "Back"}, headers=agent_headers), 409, "invalid_transition"
    )
    assert_error(client.post(f"{url}/approve", headers=lead_headers), 409, "invalid_transition")


def test_archiving_an_approved_article_removes_it_from_the_assistant(
    client, customer_headers, lead_headers
):
    article = article_by_title(client, lead_headers, "Gift cards")
    client.post(f"{ARTICLES_URL}/{article['article_id']}/archive", headers=lead_headers)
    answer = chat(client, customer_headers, "Do Timberwick gift cards expire?")
    assert all(c["title"] != "Gift cards" for c in answer["citations"])


def test_knowledge_base_keeps_at_least_one_article(client, lead_headers):
    items = client.get(f"{ARTICLES_URL}?status=approved", headers=lead_headers).json()["items"]
    for item in items[:-1]:
        client.post(f"{ARTICLES_URL}/{item['article_id']}/archive", headers=lead_headers)
    last = client.post(f"{ARTICLES_URL}/{items[-1]['article_id']}/archive", headers=lead_headers)
    assert_error(last, 409, "conflict")


def test_article_validation(client, agent_headers):
    bad = dict(NEW_ARTICLE, body="short")
    assert_error(client.post(ARTICLES_URL, json=bad, headers=agent_headers), 400, "invalid_input")
    bad = dict(NEW_ARTICLE, category="kayaks")
    assert_error(client.post(ARTICLES_URL, json=bad, headers=agent_headers), 400, "invalid_input")
    missing = client.post(f"{ARTICLES_URL}/does-not-exist/approve", headers=agent_headers)
    assert missing.status_code in (403, 404)


def test_customers_cannot_manage_articles(client, customer_headers):
    assert_error(client.get(ARTICLES_URL, headers=customer_headers), 403, "forbidden")


def test_public_help_center_and_config(client):
    articles = client.get("/api/v1/help/articles").json()["items"]
    assert len(articles) >= 30
    assert {"article_id", "title", "category", "body"} == set(articles[0])
    config = client.get("/api/v1/help/config").json()
    assert config == {"version": "1.0.0", "ai_mode": "extractive", "show_demo_accounts": True}
