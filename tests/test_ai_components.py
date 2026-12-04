"""
Author: Belqis Wahidi

Unit tests for the smaller AI components: intent detection, confidence calibration, privacy
redaction, and reply generation (extractive and Claude, with a fake client so no network call
or API key is ever needed).
"""

import json
from types import SimpleNamespace

import pytest

from app.ai.calibration import ConfidenceCalibrator, load_calibration_set, match_features
from app.ai.generator import (
    ANSWER_SCHEMA,
    SYSTEM_PROMPT,
    ClaudeGenerator,
    ExtractiveGenerator,
    build_user_prompt,
)
from app.ai.intents import IntentDetector, load_rules
from app.ai.privacy import redact
from app.ai.retriever import Article, KnowledgeMatch, KnowledgeRetriever, load_articles_json
from app.config import DATA_DIR

ARTICLES = [
    Article("a1", "Gift cards", "Gift cards never expire.", ("Do gift cards expire?",)),
    Article("a2", "Store hours", "Open 9 to 9 every day.", ("When are you open?",)),
]


@pytest.fixture(scope="module")
def detector():
    return IntentDetector.from_files(
        DATA_DIR / "escalation_rules.json", DATA_DIR / "intent_examples.json"
    )


# -- Intents -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "intent", "source"),
    [
        ("I want to talk to a real person", "agent_request", "rule"),
        ("Please change my shipping address on my account", "account_change", "rule"),
        ("Where is my order TW-10482?", "order_status", "rule"),
        ("How many reward points do I have?", "rewards_balance", "rule"),
        ("hey there!", "greeting", "model"),
        ("How long do refunds take?", "question", "default"),
    ],
)
def test_intent_detection(detector, text, intent, source):
    result = detector.detect(text)
    assert result.intent == intent
    assert result.source == source


def test_escalation_rules_win_over_lookups(detector):
    # Asks for a person AND mentions an order: the person request must win.
    assert detector.detect("Let me talk to a human about order TW-10482").intent == (
        "agent_request"
    )


def test_rules_file_only_uses_known_intents():
    assert set(load_rules(DATA_DIR / "escalation_rules.json")) <= {
        "agent_request",
        "account_change",
        "order_status",
        "rewards_balance",
    }


def test_unknown_rule_intent_is_rejected():
    with pytest.raises(ValueError):
        IntentDetector({"make_coffee": ["coffee"]})


def test_detector_without_model_defaults_to_question():
    detector = IntentDetector({"agent_request": [r"\bhuman\b"]})
    assert detector.detect("hello").intent == "question"
    assert detector.matches_rule("a human please", "agent_request")


# -- Calibration -------------------------------------------------------------------------


def test_match_features_shape():
    assert match_features([]) == [0.0] * 5
    top = KnowledgeMatch("a", "A", "", 0.8, phrase_score=0.9, article_score=0.7, query_terms=14)
    second = KnowledgeMatch("b", "B", "", 0.5)
    assert match_features([top, second]) == pytest.approx([0.8, 0.3, 0.9, 0.7, 10.0])


def test_calibrator_fits_and_reports():
    retriever = KnowledgeRetriever(load_articles_json(DATA_DIR / "knowledge_base.json"))
    labeled = load_calibration_set(DATA_DIR / "calibration_set.json")
    calibrator = ConfidenceCalibrator.fit(retriever, labeled)
    assert calibrator.is_calibrated
    assert calibrator.report.samples == len(labeled)
    assert 0 < calibrator.report.brier_score < 0.25

    good = calibrator.confidence(retriever.search("How long do refunds take?"))
    bad = calibrator.confidence(retriever.search("Do you sell kayaks?"))
    assert 0.0 <= bad < good <= 1.0
    assert calibrator.confidence([]) == 0.0


def test_calibrator_falls_back_with_one_class():
    retriever = KnowledgeRetriever(ARTICLES)
    calibrator = ConfidenceCalibrator.fit(retriever, [("Do gift cards expire?", "Gift cards")])
    assert not calibrator.is_calibrated
    matches = retriever.search("Do gift cards expire?")
    assert calibrator.confidence(matches) == matches[0].relevance_score


# -- Privacy -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("my card is 4111 1111 1111 1111", "my card is [card number]"),
        ("email me at pat@example.com", "email me at [email]"),
        ("ssn 123-45-6789", "ssn [ssn]"),
        ("call (555) 123-4567 today", "call [phone] today"),
        ("order TW-10482 is late", "order TW-10482 is late"),
    ],
)
def test_redaction(text, expected):
    assert redact(text) == expected


# -- Generators --------------------------------------------------------------------------


def test_extractive_generator_returns_the_approved_text():
    reply = ExtractiveGenerator().generate("Do gift cards expire?", ARTICLES, [])
    assert reply.text == "Gift cards never expire."
    assert reply.cited_article_ids == ["a1"]
    assert reply.generated_by == "extractive"


def test_user_prompt_wraps_and_redacts_customer_text():
    prompt = build_user_prompt("my email is pat@example.com", ARTICLES, ["card 4111111111111111"])
    assert '<article id="a1" title="Gift cards">' in prompt
    assert "pat@example.com" not in prompt and "[email]" in prompt
    assert "4111111111111111" not in prompt
    assert "<customer_message>" in prompt


def test_system_prompt_and_schema_keep_answers_grounded():
    assert "ONLY the help articles" in SYSTEM_PROMPT
    assert set(ANSWER_SCHEMA["required"]) == {"answerable", "answer", "cited_article_ids"}


class FakeMessages:
    def __init__(self, payload=None, stop_reason="end_turn", error=None):
        self.payload = payload
        self.stop_reason = stop_reason
        self.error = error
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        text = json.dumps(self.payload) if isinstance(self.payload, dict) else self.payload
        return SimpleNamespace(
            stop_reason=self.stop_reason,
            content=[SimpleNamespace(type="text", text=text)],
        )


def fake_claude(**kwargs) -> tuple[ClaudeGenerator, FakeMessages]:
    messages = FakeMessages(**kwargs)
    client = SimpleNamespace(beta=SimpleNamespace(messages=messages))
    return ClaudeGenerator("claude-opus-5-5", 5.0, client=client), messages


def test_claude_generator_returns_a_grounded_answer():
    generator, messages = fake_claude(
        payload={"answerable": True, "answer": "They never expire!", "cited_article_ids": ["a1"]}
    )
    reply = generator.generate("Do gift cards expire?", ARTICLES, [])
    assert reply.text == "They never expire!"
    assert reply.cited_article_ids == ["a1"]
    assert reply.generated_by == "claude"

    request = messages.calls[0]
    assert request["model"] == "claude-opus-5-5"
    assert request["output_config"]["format"]["type"] == "json_schema"
    assert request["system"][0]["cache_control"] == {"type": "ephemeral"}


def test_claude_generator_drops_citations_it_was_not_given():
    generator, _ = fake_claude(
        payload={"answerable": True, "answer": "Yes.", "cited_article_ids": ["a1", "zzz", "a1"]}
    )
    assert generator.generate("q", ARTICLES, []).cited_article_ids == ["a1"]


def test_claude_generator_reports_unanswerable():
    generator, _ = fake_claude(payload={"answerable": False, "answer": "", "cited_article_ids": []})
    assert generator.generate("Do you sell kayaks?", ARTICLES, []).answerable is False


@pytest.mark.parametrize(
    "fake",
    [
        {"error": TimeoutError("slow")},
        {"payload": "not json"},
        {"payload": {"answerable": True, "answer": "", "cited_article_ids": ["a1"]}},
        {"payload": {"answerable": True, "answer": "Hi", "cited_article_ids": ["unknown"]}},
        {"payload": {"answerable": True, "answer": "x", "cited_article_ids": []}},
        {"payload": {}, "stop_reason": "refusal"},
    ],
)
def test_claude_failures_fall_back_to_the_extractive_reply(fake):
    generator, _ = fake_claude(**fake)
    reply = generator.generate("Do gift cards expire?", ARTICLES, [])
    assert reply.generated_by == "extractive"
    assert reply.text == "Gift cards never expire."
