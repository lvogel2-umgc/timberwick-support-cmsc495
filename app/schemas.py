"""
Author: Luke Vogel

Request and response contracts for the public API. Requests reject unknown fields, IDs are
UUID strings, and timestamps are ISO 8601 in UTC. Every field added in 1.0 is optional or has
a default, so Alpha clients keep working.
"""

import re
import uuid
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

TicketStatus = Literal["open", "assigned", "resolved"]
TicketQueue = Literal["general", "orders", "returns", "products", "accounts"]
ArticleCategory = Literal["general", "orders", "returns", "products"]
ArticleStatus = Literal["draft", "approved", "archived"]
Rating = Literal["helpful", "not_helpful"]

EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def to_utc_iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    # SQLite returns timestamps without a time zone, but they are always stored in UTC.
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat()


class RequestModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


def normalize_email(value: str) -> str:
    """Emails are compared case-insensitively, so they are always stored and checked lowercase."""
    return value.strip().lower()


# -- Errors -------------------------------------------------------------------------------


class ErrorDetail(BaseModel):
    code: str
    message: str
    request_id: str


class ErrorResponse(BaseModel):
    error: ErrorDetail


# Documented error responses, so /docs shows the shared error format the API really returns.
ERROR_RESPONSES = {
    400: {"model": ErrorResponse, "description": "Invalid input or invalid status change"},
    401: {"model": ErrorResponse, "description": "Missing, invalid, or expired token"},
    403: {"model": ErrorResponse, "description": "Wrong role, queue, or not your conversation"},
    404: {"model": ErrorResponse, "description": "Resource not found"},
    409: {"model": ErrorResponse, "description": "Conflict with the current state"},
    429: {"model": ErrorResponse, "description": "Too many requests; see Retry-After"},
}


def error_responses(*codes: int) -> dict:
    return {code: ERROR_RESPONSES[code] for code in codes}


# -- Auth ---------------------------------------------------------------------------------


class LoginRequest(RequestModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def normalize(cls, value: str) -> str:
        return normalize_email(value)


class RegisterRequest(RequestModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=10, max_length=128)
    display_name: str = Field(min_length=1, max_length=100)

    @field_validator("email")
    @classmethod
    def valid_email(cls, value: str) -> str:
        value = normalize_email(value)
        if not EMAIL_PATTERN.match(value):
            raise ValueError("must be a valid email address")
        return value

    @field_validator("display_name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("cannot be blank")
        return value


class RefreshRequest(RequestModel):
    refresh_token: str | None = Field(default=None, max_length=200)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    role: str
    expires_in: int = 0
    refresh_token: str | None = None
    display_name: str | None = None


class UserOut(BaseModel):
    user_id: str
    email: str
    role: str
    display_name: str | None
    queues: list[str]


# -- Chat ---------------------------------------------------------------------------------


class Citation(BaseModel):
    article_id: str
    title: str


class ChatMessageRequest(RequestModel):
    conversation_id: uuid.UUID | None = None
    message: str = Field(min_length=1, max_length=2000)
    client_request_id: uuid.UUID | None = Field(
        default=None,
        description="Optional. Send the same value when retrying, and the original reply is "
        "returned instead of creating a duplicate message.",
    )

    @field_validator("message")
    @classmethod
    def reject_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("message cannot be blank")
        return value.strip()


class ChatResult(BaseModel):
    conversation_id: str
    message_id: str
    reply: str
    confidence: float
    cited_article_ids: list[str]
    escalated: bool
    ticket_id: str | None = None
    citations: list[Citation] = []
    generated_by: str | None = None
    awaiting_agent: bool = False


class EscalateRequest(RequestModel):
    note: str | None = Field(default=None, max_length=500)


class MessageOut(BaseModel):
    message_id: str
    role: str
    text: str
    timestamp: str
    confidence: float | None = None
    citations: list[Citation] = []
    escalated: bool = False
    author_name: str | None = None
    feedback: Rating | None = None
    generated_by: str | None = None


class ConversationOut(BaseModel):
    id: str
    status: str
    messages: list[MessageOut]
    title: str | None = None
    ticket_id: str | None = None
    ticket_status: TicketStatus | None = None


class ConversationSummary(BaseModel):
    id: str
    title: str | None
    status: str
    updated_at: str | None
    last_message: str | None


class ConversationList(BaseModel):
    items: list[ConversationSummary]


class FeedbackRequest(RequestModel):
    rating: Rating
    comment: str | None = Field(default=None, max_length=500)


class FeedbackOut(BaseModel):
    message_id: str
    rating: Rating
    comment: str | None


# -- Tickets ------------------------------------------------------------------------------


class CustomerRef(BaseModel):
    customer_id: str
    display_name: str | None
    email: str


class TicketOut(BaseModel):
    ticket_id: str
    conversation_id: str
    reason: str
    summary: str
    status: TicketStatus
    assigned_agent_id: str | None
    created_at: str
    updated_at: str
    queue: TicketQueue = "general"
    priority: str = "normal"
    resolved_at: str | None = None
    assigned_agent_name: str | None = None
    customer: CustomerRef | None = None


class TicketList(BaseModel):
    items: list[TicketOut]


class TicketUpdateRequest(RequestModel):
    status: TicketStatus
    assigned_agent_id: uuid.UUID | None = None
    queue: TicketQueue | None = None


class AgentReplyRequest(RequestModel):
    text: str = Field(min_length=1, max_length=4000)

    @field_validator("text")
    @classmethod
    def reject_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("text cannot be blank")
        return value.strip()


class OrderOut(BaseModel):
    order_number: str
    status: str
    placed_on: str
    carrier: str | None
    tracking_number: str | None
    estimated_delivery: str | None
    items: list[str]


class CustomerProfileOut(BaseModel):
    display_name: str | None
    member_since: str | None
    rewards_tier: str | None
    rewards_points: int | None
    orders: list[OrderOut]


class TicketDetail(BaseModel):
    ticket: TicketOut
    conversation: ConversationOut
    customer_profile: CustomerProfileOut | None


# -- Knowledge base -----------------------------------------------------------------------


class ArticleOut(BaseModel):
    article_id: str
    title: str
    body: str
    category: str
    questions: list[str]
    status: ArticleStatus
    supersedes_id: str | None = None
    created_by_name: str | None = None
    approved_by_name: str | None = None
    updated_at: str | None = None
    approved_at: str | None = None


class ArticleList(BaseModel):
    items: list[ArticleOut]


class ArticleCreateRequest(RequestModel):
    title: str = Field(min_length=3, max_length=200)
    body: str = Field(min_length=10, max_length=4000)
    category: ArticleCategory = "general"
    questions: list[str] = Field(default_factory=list, max_length=30)

    @field_validator("questions")
    @classmethod
    def clean_questions(cls, value: list[str]) -> list[str]:
        cleaned = [question.strip() for question in value if question.strip()]
        if any(len(question) > 300 for question in cleaned):
            raise ValueError("each question must be 300 characters or fewer")
        return list(dict.fromkeys(cleaned))


class ArticleUpdateRequest(RequestModel):
    title: str | None = Field(default=None, min_length=3, max_length=200)
    body: str | None = Field(default=None, min_length=10, max_length=4000)
    category: ArticleCategory | None = None
    questions: list[str] | None = Field(default=None, max_length=30)

    @field_validator("questions")
    @classmethod
    def clean_questions(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        return ArticleCreateRequest.clean_questions(value)


class HelpArticle(BaseModel):
    article_id: str
    title: str
    category: str
    body: str


class HelpArticleList(BaseModel):
    items: list[HelpArticle]


# -- Metrics ------------------------------------------------------------------------------


class MetricsOut(BaseModel):
    period_days: int
    conversations: int
    customer_messages: int
    ai_replies: int
    agent_replies: int
    automation_rate: float
    escalation_rate: float
    escalations_by_reason: dict[str, int]
    tickets_by_status: dict[str, int]
    tickets_by_queue: dict[str, int]
    average_confidence: float | None
    feedback_helpful: int
    feedback_not_helpful: int
    helpful_rate: float | None
    latency_ms_p50: float | None
    latency_ms_p95: float | None
    median_resolution_minutes: float | None
    replies_by_source: dict[str, int]
    approved_articles: int
    draft_articles: int
    ai_mode: str
    confidence_threshold: float


# -- Examples shown in /docs ---------------------------------------------------------------

# Ready-made request bodies shown in the /docs "Try it out" forms. The first example in each
# group is filled in automatically; the others can be picked from the Examples dropdown.
LOGIN_EXAMPLES = {
    "customer": {
        "summary": "Demo customer account",
        "value": {"email": "customer@timberwickexample.com", "password": "customer-demo-pass"},
    },
    "agent": {
        "summary": "Demo agent account",
        "value": {"email": "agent@timberwickexample.com", "password": "agent-demo-pass"},
    },
    "admin": {
        "summary": "Demo support lead (admin) account",
        "value": {"email": "lead@timberwickexample.com", "password": "lead-demo-pass"},
    },
}

CHAT_EXAMPLES = {
    "answered": {
        "summary": "New question the AI can answer",
        "value": {"message": "Is my broken tent zipper covered by the warranty?"},
    },
    "order_status": {
        "summary": "Personal order status (uses the CRM adapter)",
        "value": {"message": "Where is my order?"},
    },
    "ask_for_person": {
        "summary": "Ask for a person (paste your conversation_id)",
        "value": {
            "conversation_id": "PASTE-CONVERSATION-ID-HERE",
            "message": "I want to talk to a real person",
        },
    },
    "not_covered": {
        "summary": "New question with no approved answer",
        "value": {"message": "Do you sell kayaks?"},
    },
    "account_change": {
        "summary": "New question that needs an account change",
        "value": {"message": "I forgot my password"},
    },
}

TICKET_UPDATE_EXAMPLES = {
    "resolve": {"summary": "Resolve the ticket", "value": {"status": "resolved"}},
    "assign": {"summary": "Assign the ticket to yourself", "value": {"status": "assigned"}},
    "transfer": {
        "summary": "Move the ticket to another queue",
        "value": {"status": "open", "queue": "returns"},
    },
}
