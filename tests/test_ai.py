"""
Author: Belqis Wahidi

Unit tests for the KnowledgeRetriever and AIOrchestrator.
"""

import pytest

from app.ai.orchestrator import AIOrchestrator, describe_order
from app.ai.retriever import Article, KnowledgeRetriever, load_articles_json, stem, stemmed_terms
from app.config import DATA_DIR
from app.crm import CustomerProfile, DemoCRMAdapter, OrderSummary
from tests.helpers import make_settings

KB_PATH = DATA_DIR / "knowledge_base.json"


@pytest.fixture(scope="module")
def retriever():
    return KnowledgeRetriever.from_json(KB_PATH)


@pytest.fixture(scope="module")
def orchestrator():
    return AIOrchestrator.from_settings(make_settings(), load_articles_json(KB_PATH))


@pytest.fixture(scope="module")
def alex() -> CustomerProfile:
    return DemoCRMAdapter.from_json(DATA_DIR / "crm_demo.json").get_profile(
        "customer@timberwickexample.com"
    )


# -- Retriever ---------------------------------------------------------------------------


def test_stemming_handles_common_suffixes():
    assert stem("returning") == "return"
    assert stem("policies") == "policy"
    assert stem("boxes") == "box"
    assert stem("gas") == "gas"  # too short to strip
    assert stemmed_terms("Refund timing") == ["refund", "tim", "refund tim"]


def test_retriever_finds_matching_article(retriever):
    matches = retriever.search("How long do refunds take?")
    assert matches[0].title == "Refund timing"
    assert 0.0 < matches[0].relevance_score <= 1.0
    assert matches[0].category == "returns"


def test_retriever_tolerates_different_word_forms(retriever):
    assert retriever.search("my item is backordered")[0].title == "Backorders and preorders"


def test_retriever_results_are_sorted_and_limited(retriever):
    matches = retriever.search("return shipping label for my order", top_k=3)
    assert 1 <= len(matches) <= 3
    scores = [match.relevance_score for match in matches]
    assert scores == sorted(scores, reverse=True)


def test_retriever_exposes_both_signals_for_calibration(retriever):
    match = retriever.search("Do you price match?")[0]
    assert match.phrase_score > 0 and match.article_score > 0
    assert match.query_terms >= 2


def test_retriever_returns_empty_list_when_nothing_matches(retriever):
    assert retriever.search("quantum chromodynamics lattice") == []


def test_retriever_scores_every_article(retriever):
    assert len(retriever.scores("refund")) == retriever.article_count


def test_retriever_rejects_bad_top_k(retriever):
    with pytest.raises(ValueError):
        retriever.search("refund", top_k=0)


def test_retriever_needs_articles():
    with pytest.raises(ValueError):
        KnowledgeRetriever([])


def test_retriever_works_with_custom_articles():
    articles = [
        Article("a1", "Gift cards", "Gift cards never expire.", ("Do gift cards expire?",)),
        Article("a2", "Store hours", "Open 9 to 9.", ("When are you open?",)),
    ]
    retriever = KnowledgeRetriever(articles)
    assert retriever.search("Do gift cards expire?")[0].article_id == "a1"
    assert retriever.get_article("a2").title == "Store hours"
    assert [a.article_id for a in retriever.articles()] == ["a1", "a2"]


def test_knowledge_base_file_is_well_formed():
    articles = load_articles_json(KB_PATH)
    assert len(articles) >= 30
    assert len({a.article_id for a in articles}) == len(articles)
    assert {a.category for a in articles} <= {"general", "orders", "returns", "products"}
    assert all(a.questions for a in articles)


# -- Orchestrator: knowledge answers -----------------------------------------------------


def test_orchestrator_answers_with_citation(orchestrator):
    result = orchestrator.respond("Do you offer free shipping?")
    assert not result.needs_escalation
    assert result.confidence >= orchestrator.threshold
    assert result.generated_by == "extractive"
    cited = orchestrator.retriever.get_article(result.cited_article_ids[0])
    assert cited.title == "Shipping options and costs"
    assert result.reply == cited.body
    assert result.queue == "orders"


def test_mentioning_an_agent_is_not_a_request_for_one(orchestrator):
    result = orchestrator.respond(
        "The agent I spoke with said my refund was approved, when will I get it?"
    )
    assert not result.needs_escalation
    assert orchestrator.retriever.get_article(result.cited_article_ids[0]).title == "Refund timing"


def test_follow_up_question_uses_earlier_context(orchestrator):
    alone = orchestrator.respond("what about used gear?")
    with_context = orchestrator.respond(
        "what about used gear?", sanitized_context=["What is your return policy?"]
    )
    assert alone.needs_escalation
    assert not with_context.needs_escalation
    title = orchestrator.retriever.get_article(with_context.cited_article_ids[0]).title
    assert title == "Return policy"


@pytest.mark.parametrize(
    ("message", "intent"),
    [("hello there", "greeting"), ("thanks so much!", "thanks"), ("bye for now", "goodbye")],
)
def test_small_talk_gets_a_friendly_reply(orchestrator, message, intent):
    result = orchestrator.respond(message)
    assert not result.needs_escalation
    assert result.intent == intent
    assert result.cited_article_ids == []


# -- Orchestrator: escalations -----------------------------------------------------------


@pytest.mark.parametrize(
    "message",
    [
        "I want to talk to a real person",
        "Can I speak with an agent?",
        "human please",
        "Can I talk to a manager?",
        "I need a supervisor",
        "is there anyone real I can chat with",
    ],
)
def test_escalates_when_customer_asks_for_person(orchestrator, message):
    result = orchestrator.respond(message)
    assert result.needs_escalation
    assert result.reason == "customer_requested_agent"
    assert result.cited_article_ids == []


@pytest.mark.parametrize(
    "message", ["Please update the credit card on my account", "I forgot my password"]
)
def test_account_changes_go_to_the_accounts_queue(orchestrator, message):
    result = orchestrator.respond(message)
    assert result.needs_escalation
    assert result.reason == "account_change_requires_agent"
    assert result.queue == "accounts"
    assert result.priority == "high"


def test_unknown_topic_escalates(orchestrator):
    result = orchestrator.respond("Can you help me file my taxes?")
    assert result.needs_escalation
    assert result.reason in ("no_approved_answer", "low_confidence")


def test_nonsense_escalates_with_zero_confidence(orchestrator):
    result = orchestrator.respond("zxqv plorb")
    assert result.needs_escalation
    assert result.reason == "no_approved_answer"
    assert result.confidence == 0.0


def test_frustrated_customers_get_high_priority(orchestrator):
    result = orchestrator.respond("This is ridiculous, I want a human now")
    assert result.priority == "high"


def test_handoff_is_routed_to_the_topic_queue(orchestrator):
    result = orchestrator.respond(
        "I want to talk to a person", sanitized_context=["How do I start a return?"]
    )
    assert result.queue == "returns"
    assert orchestrator.suggest_queue(["How do I start a return?"]) == "returns"
    assert orchestrator.suggest_queue([]) == "general"


def test_strict_threshold_escalates_low_confidence():
    strict = AIOrchestrator.from_settings(
        make_settings(confidence_threshold=0.99), load_articles_json(KB_PATH)
    )
    result = strict.respond("Can I rent a tent for the weekend?")
    assert result.needs_escalation
    assert result.reason == "low_confidence"
    assert 0.0 < result.confidence < 0.99


def test_rejects_invalid_threshold(retriever):
    with pytest.raises(ValueError):
        AIOrchestrator(retriever, confidence_threshold=1.5)


def test_missing_article_escalates_instead_of_crashing():
    class BrokenIndex(KnowledgeRetriever):
        def get_article(self, article_id):
            return None

    articles = [Article("a1", "Gift cards", "Gift cards never expire.", ("Do gift cards expire?",))]
    result = AIOrchestrator(BrokenIndex(articles), 0.30).respond("Do gift cards expire?")
    assert result.needs_escalation
    assert result.reason == "no_approved_answer"


def test_unanswerable_generation_escalates(retriever):
    from app.ai.generator import GeneratedReply

    class Declines:
        name = "claude"

        def generate(self, question, articles, context):
            return GeneratedReply("", [], answerable=False, generated_by="claude")

    result = AIOrchestrator(retriever, 0.30, generator=Declines()).respond("Do you price match?")
    assert result.needs_escalation
    assert result.reason == "no_approved_answer"
    assert result.confidence > 0


# -- Orchestrator: personal answers from the CRM -----------------------------------------


def test_order_status_comes_from_the_crm(orchestrator, alex):
    result = orchestrator.respond("When will TW-10482 arrive?", customer_scope=alex)
    assert not result.needs_escalation
    assert result.generated_by == "crm"
    assert "1Z999AA10123456784" in result.reply
    assert result.queue == "orders"


def test_where_is_my_order_lists_recent_orders(orchestrator, alex):
    result = orchestrator.respond("Where is my order?", customer_scope=alex)
    assert result.generated_by == "crm"
    assert "TW-10517" in result.reply and "TW-10482" in result.reply


def test_unknown_order_number_escalates(orchestrator, alex):
    result = orchestrator.respond("Where is order TW-99999?", customer_scope=alex)
    assert result.needs_escalation
    assert result.reason == "order_not_found"
    assert "TW-99999" in result.reply


def test_order_question_without_profile_uses_the_tracking_article(orchestrator):
    result = orchestrator.respond("Where is my order?")
    assert not result.needs_escalation
    assert orchestrator.retriever.get_article(result.cited_article_ids[0]).title == (
        "Tracking an order"
    )


def test_rewards_balance_comes_from_the_crm(orchestrator, alex):
    result = orchestrator.respond("How many rewards points do I have?", customer_scope=alex)
    assert result.generated_by == "crm"
    assert "1,240" in result.reply
    assert "$60" in result.reply


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("processing", "being prepared"),
        ("shipped", "shipped with UPS"),
        ("delivered", "was delivered"),
        ("backordered", "backordered"),
        ("returned", "has the status: returned"),
    ],
)
def test_describe_order_covers_each_status(status, expected):
    order = OrderSummary("TW-12345", status, "2026-11-01", "UPS", None, "2026-11-05", ("Tent",))
    assert expected in describe_order(order)


# -- Orchestrator: knowledge base reload -------------------------------------------------


def test_reload_swaps_the_knowledge_base():
    articles = load_articles_json(KB_PATH)
    orchestrator = AIOrchestrator(KnowledgeRetriever(articles), 0.30)
    orchestrator.reload([Article("x1", "Kayak rentals", "We rent kayaks.", ("Rent a kayak?",))])
    assert orchestrator.retriever.article_count == 1
    assert orchestrator.respond("Can I rent a kayak?").cited_article_ids == ["x1"]
