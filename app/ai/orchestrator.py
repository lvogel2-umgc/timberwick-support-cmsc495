"""
Author: Belqis Wahidi

AIOrchestrator: decides how the AI responds to one customer message.

The pipeline, in order:

1. Intent detection (rules, then a classifier). Requests for a person and account changes are
   escalated straight away, because the AI is not allowed to handle them.
2. Personal lookups. Order status and rewards balance questions are answered from the
   customer's CRM profile (permitted fields only) when one is available.
3. Knowledge retrieval with calibrated confidence. A short follow-up such as "what about used
   gear?" is retried together with the customer's previous message for context.
4. Reply generation from the retrieved approved articles (extractive, or grounded Claude
   generation when enabled).
5. Anything the AI cannot answer confidently becomes an escalation, routed to the right agent
   queue with a priority.

The orchestrator never touches the database. The approved knowledge base can be swapped at
runtime with reload(), which also refits the confidence calibrator.
"""

import logging
import re
import threading
from dataclasses import dataclass, field
from datetime import date

from app.ai.calibration import ConfidenceCalibrator, LabeledQuestion, load_calibration_set
from app.ai.generator import ClaudeGenerator, ExtractiveGenerator, ReplyGenerator
from app.ai.intents import SMALL_TALK, IntentDetector, IntentResult
from app.ai.retriever import Article, KnowledgeMatch, KnowledgeRetriever
from app.crm import ORDER_NUMBER_PATTERN, CustomerProfile, OrderSummary

logger = logging.getLogger(__name__)

QUEUES = ("general", "orders", "returns", "products", "accounts")

ESCALATION_REPLY = (
    "I want to make sure you get the right help, so I'm connecting you with a support agent."
)
LOW_CONFIDENCE_REPLY = (
    "I'm not confident I have the right answer for that, so I'm passing your question to a "
    "support agent."
)
SMALL_TALK_REPLIES = {
    "greeting": (
        "Hi! I'm the Timberwick Outfitters support assistant. Ask me about orders, returns, "
        "shipping, gear, or rewards and I'll find the answer for you."
    ),
    "thanks": "You're welcome! Is there anything else I can help you with?",
    "goodbye": "Thanks for chatting with Timberwick Outfitters. Enjoy your time outdoors!",
}
FRUSTRATION_PATTERN = re.compile(
    r"\b(ridiculous|unacceptable|furious|angry|terrible|worst|awful|still waiting|"
    r"third time|again and again|fed up)\b",
    re.IGNORECASE,
)


@dataclass
class AIResult:
    reply: str
    confidence: float
    cited_article_ids: list[str] = field(default_factory=list)
    needs_escalation: bool = False
    reason: str | None = None
    intent: str = "question"
    generated_by: str = "rules"  # rules, extractive, claude, or crm
    queue: str = "general"
    priority: str = "normal"


@dataclass(frozen=True)
class _KnowledgeState:
    retriever: KnowledgeRetriever
    calibrator: ConfidenceCalibrator


def _format_date(value: str | None) -> str:
    if not value:
        return "soon"
    parsed = date.fromisoformat(value)
    return f"{parsed:%b} {parsed.day}, {parsed.year}"


def describe_order(order: OrderSummary) -> str:
    items = " and ".join(order.items) if order.items else "your items"
    label = f"Order {order.order_number} ({items})"
    if order.status == "processing":
        return (
            f"{label} is being prepared at our warehouse. "
            f"Estimated delivery: {_format_date(order.estimated_delivery)}."
        )
    if order.status == "shipped":
        tracking = f", tracking number {order.tracking_number}," if order.tracking_number else ""
        return (
            f"{label} shipped with {order.carrier or 'our carrier'}{tracking} and should "
            f"arrive by {_format_date(order.estimated_delivery)}."
        )
    if order.status == "delivered":
        return f"{label} was delivered on {_format_date(order.estimated_delivery)}."
    if order.status == "backordered":
        return (
            f"{label} is backordered and expected by "
            f"{_format_date(order.estimated_delivery)}. You won't be charged until it ships."
        )
    return f"{label} has the status: {order.status}."


class AIOrchestrator:
    """Coordinates intents, personal lookups, retrieval, and generation for one message."""

    def __init__(
        self,
        retriever: KnowledgeRetriever,
        confidence_threshold: float,
        calibrator: ConfidenceCalibrator | None = None,
        intents: IntentDetector | None = None,
        generator: ReplyGenerator | None = None,
        calibration_set: list[LabeledQuestion] | None = None,
    ) -> None:
        if not 0.0 <= confidence_threshold <= 1.0:
            raise ValueError("confidence_threshold must be between 0.0 and 1.0.")
        self._threshold = confidence_threshold
        self._intents = intents or IntentDetector({})
        self._generator = generator or ExtractiveGenerator()
        self._calibration_set = calibration_set
        if calibrator is None:
            calibrator = (
                ConfidenceCalibrator.fit(retriever, calibration_set)
                if calibration_set
                else ConfidenceCalibrator.identity()
            )
        self._kb = _KnowledgeState(retriever, calibrator)
        self._reload_lock = threading.Lock()

    @classmethod
    def from_settings(cls, settings, articles: list[Article]) -> "AIOrchestrator":
        """Build the production orchestrator: calibrated, with rules, classifier, and generator."""
        retriever = KnowledgeRetriever(articles)
        calibration_set = (
            load_calibration_set(settings.calibration_set_path)
            if settings.calibration_set_path.exists()
            else None
        )
        if calibration_set is None:
            logger.warning("No calibration set found; confidence is the raw retrieval score.")
        intents = IntentDetector.from_files(
            settings.escalation_rules_path, settings.intent_examples_path
        )
        generator: ReplyGenerator = ExtractiveGenerator()
        if settings.ai_reply_mode == "claude":
            generator = ClaudeGenerator(settings.anthropic_model, settings.llm_timeout_seconds)
        return cls(
            retriever,
            settings.confidence_threshold,
            intents=intents,
            generator=generator,
            calibration_set=calibration_set,
        )

    # -- Knowledge base management -------------------------------------------------------

    @property
    def retriever(self) -> KnowledgeRetriever:
        return self._kb.retriever

    @property
    def calibrator(self) -> ConfidenceCalibrator:
        return self._kb.calibrator

    @property
    def generator_name(self) -> str:
        return self._generator.name

    @property
    def threshold(self) -> float:
        return self._threshold

    def reload(self, articles: list[Article]) -> None:
        """Swap in a new approved article set. In-flight requests keep the old snapshot."""
        with self._reload_lock:
            retriever = KnowledgeRetriever(articles)
            calibrator = (
                ConfidenceCalibrator.fit(retriever, self._calibration_set)
                if self._calibration_set
                else ConfidenceCalibrator.identity()
            )
            self._kb = _KnowledgeState(retriever, calibrator)
        logger.info("Knowledge base reloaded with %d approved articles.", len(articles))

    def suggest_queue(self, customer_messages: list[str]) -> str:
        """The agent queue for a conversation, from what the customer has been asking about."""
        if not customer_messages:
            return "general"
        return self._queue_hint(self._kb, customer_messages[-1], customer_messages[:-1])

    # -- Responding ----------------------------------------------------------------------

    def respond(
        self,
        message: str,
        sanitized_context: list[str] | None = None,
        customer_scope: CustomerProfile | None = None,
    ) -> AIResult:
        """Answer one customer message.

        sanitized_context: the customer's earlier messages in this conversation, already
        redacted. customer_scope: the customer's CRM profile (permitted fields only).
        """
        text = message.strip()
        context = sanitized_context or []
        kb = self._kb  # one consistent snapshot even if reload() runs mid-request
        intent = self._intents.detect(text)
        priority = "high" if FRUSTRATION_PATTERN.search(text) else "normal"

        if intent.intent == "agent_request":
            queue = self._queue_hint(kb, text, context)
            return self._escalate(
                ESCALATION_REPLY, "customer_requested_agent", intent, queue, priority
            )
        if intent.intent == "account_change":
            return self._escalate(
                ESCALATION_REPLY, "account_change_requires_agent", intent, "accounts", "high"
            )
        if intent.intent == "order_status":
            personal = self._order_answer(text, customer_scope, intent, priority)
            if personal is not None:
                return personal
        if intent.intent == "rewards_balance" and customer_scope and customer_scope.rewards:
            rewards = customer_scope.rewards
            value = rewards.points // 100 * 5
            return AIResult(
                reply=(
                    f"You're a {rewards.tier} member with {rewards.points:,} Trailhead Rewards "
                    f"points. That's ${value} in rewards, since every 100 points becomes a "
                    "$5 reward."
                ),
                confidence=0.95,
                intent=intent.intent,
                generated_by="crm",
                queue="general",
            )

        matches, confidence = self._search(kb, text, context)
        if not matches or confidence < self._threshold:
            if intent.intent in SMALL_TALK:
                return AIResult(
                    SMALL_TALK_REPLIES[intent.intent],
                    intent.confidence,
                    intent=intent.intent,
                    generated_by="rules",
                )
            reason = "low_confidence" if matches else "no_approved_answer"
            queue = matches[0].category if matches else "general"
            result = self._escalate(LOW_CONFIDENCE_REPLY, reason, intent, queue, priority)
            result.confidence = confidence
            return result

        articles = [kb.retriever.get_article(match.article_id) for match in matches]
        articles = [article for article in articles if article is not None]
        if not articles or articles[0].article_id != matches[0].article_id:
            # The index and article list disagree; hand off instead of failing.
            logger.warning("Matched article %s was not found; escalating.", matches[0].article_id)
            return self._escalate(LOW_CONFIDENCE_REPLY, "no_approved_answer", intent, "general")

        generated = self._generator.generate(text, articles, context)
        if not generated.answerable:
            result = self._escalate(
                LOW_CONFIDENCE_REPLY, "no_approved_answer", intent, articles[0].category, priority
            )
            result.confidence = confidence
            return result

        return AIResult(
            reply=generated.text,
            confidence=confidence,
            cited_article_ids=generated.cited_article_ids,
            intent=intent.intent,
            generated_by=generated.generated_by,
            queue=articles[0].category,
        )

    # -- Helpers ---------------------------------------------------------------------------

    def _search(
        self, kb: _KnowledgeState, text: str, context: list[str]
    ) -> tuple[list[KnowledgeMatch], float]:
        matches = kb.retriever.search(text, top_k=3)
        confidence = kb.calibrator.confidence(matches)
        if confidence < self._threshold and context:
            # A short follow-up often only makes sense with the previous question.
            expanded = kb.retriever.search(f"{context[-1]} {text}", top_k=3)
            expanded_confidence = kb.calibrator.confidence(expanded)
            if expanded_confidence > confidence:
                return expanded, expanded_confidence
        return matches, confidence

    def _queue_hint(self, kb: _KnowledgeState, text: str, context: list[str]) -> str:
        """Route a handoff to the queue of the topic the customer was asking about."""
        for candidate in (text, *reversed(context)):
            matches = kb.retriever.search(candidate, top_k=1)
            if matches and matches[0].relevance_score >= 0.3:
                return matches[0].category
        return "general"

    def _order_answer(
        self,
        text: str,
        profile: CustomerProfile | None,
        intent: IntentResult,
        priority: str,
    ) -> AIResult | None:
        number = ORDER_NUMBER_PATTERN.search(text)
        if profile is None or not profile.orders:
            if number:
                return self._order_not_found(number.group().upper(), intent, priority)
            return None  # fall back to the general tracking article

        if number:
            order = profile.find_order(number.group())
            if order is None:
                return self._order_not_found(number.group().upper(), intent, priority)
            reply = describe_order(order)
        else:
            recent = profile.orders[:3]
            lines = "\n".join(describe_order(order) for order in recent)
            reply = f"Here's the latest on your recent orders:\n{lines}"

        return AIResult(
            reply=reply,
            confidence=0.95,
            intent=intent.intent,
            generated_by="crm",
            queue="orders",
        )

    def _order_not_found(self, number: str, intent: IntentResult, priority: str) -> AIResult:
        reply = (
            f"I couldn't find order {number} on your account, so I'm passing this to a "
            "support agent who can look into it."
        )
        return self._escalate(reply, "order_not_found", intent, "orders", priority)

    @staticmethod
    def _escalate(
        reply: str,
        reason: str,
        intent: IntentResult,
        queue: str = "general",
        priority: str = "normal",
    ) -> AIResult:
        return AIResult(
            reply=reply,
            confidence=0.0,
            needs_escalation=True,
            reason=reason,
            intent=intent.intent,
            generated_by="rules",
            queue=queue if queue in QUEUES else "general",
            priority=priority,
        )
