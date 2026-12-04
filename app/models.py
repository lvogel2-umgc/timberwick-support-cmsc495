"""
Author: Jacob Wills-Brennan

Database tables for users, conversations, messages, support tickets, knowledge base articles,
answer feedback, and refresh tokens. IDs are UUID strings and timestamps are stored in UTC.

The schema is versioned with Alembic (see migrations/). Any change here needs a matching
migration; tests/test_migrations.py fails if the two drift apart.
"""

import uuid
from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base

ROLES = ("customer", "agent", "admin")
TICKET_QUEUES = ("general", "orders", "returns", "products", "accounts")


def new_id() -> str:
    return str(uuid.uuid4())


def utc_now() -> datetime:
    return datetime.now(UTC)


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(20))  # customer, agent, or admin
    display_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # Ticket queues an agent may work. Admins see every queue. Empty for customers.
    queues: Mapped[list[str]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    customer_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="open")  # "open" or "escalated"
    title: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=True
    )

    # Messages are ordered by a per-conversation sequence number, so a customer message and
    # its reply always stay in order even when they share a timestamp.
    messages: Mapped[list["Message"]] = relationship(
        back_populates="conversation",
        order_by=lambda: (Message.sequence, Message.created_at),
    )
    customer: Mapped[User] = relationship(foreign_keys=[customer_id])


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (UniqueConstraint("client_request_id", name="uq_messages_client_request_id"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    role: Mapped[str] = mapped_column(String(20))  # customer, assistant, or agent
    text: Mapped[str] = mapped_column(Text)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    cited_article_ids: Mapped[list[str]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    sequence: Mapped[int] = mapped_column(Integer, default=0)
    # Agent replies record who wrote them.
    author_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    # Customer messages: optional client-supplied ID used to ignore duplicate retries.
    client_request_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    # Assistant replies: which customer message they answer and how they were produced.
    reply_to_id: Mapped[str | None] = mapped_column(ForeignKey("messages.id"), nullable=True)
    escalated: Mapped[bool] = mapped_column(Boolean, default=False)
    escalation_reason: Mapped[str | None] = mapped_column(String(100), nullable=True)
    ticket_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    intent: Mapped[str | None] = mapped_column(String(50), nullable=True)
    generated_by: Mapped[str | None] = mapped_column(String(20), nullable=True)
    latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)

    conversation: Mapped[Conversation] = relationship(back_populates="messages")
    author: Mapped[User | None] = relationship(foreign_keys=[author_id])


class Ticket(Base):
    __tablename__ = "tickets"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    reason: Mapped[str] = mapped_column(String(100))
    summary: Mapped[str] = mapped_column(String(255))
    # open, assigned, or resolved. Indexed because the agent ticket list filters by status
    # and sorts by created_at.
    status: Mapped[str] = mapped_column(String(20), default="open", index=True)
    queue: Mapped[str] = mapped_column(String(20), default="general", index=True)
    priority: Mapped[str] = mapped_column(String(10), default="normal")  # normal or high
    assigned_agent_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    conversation: Mapped[Conversation] = relationship()
    assigned_agent: Mapped[User | None] = relationship(foreign_keys=[assigned_agent_id])


class Article(Base):
    """A knowledge base article. Only approved articles are used by the AI."""

    __tablename__ = "articles"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(20), default="general")
    questions: Mapped[list[str]] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    # A draft that edits an approved article points at it; approving the draft archives it.
    supersedes_id: Mapped[str | None] = mapped_column(ForeignKey("articles.id"), nullable=True)
    created_by_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    approved_by_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Feedback(Base):
    """A customer's rating of one AI reply. One rating per message; a new rating replaces it."""

    __tablename__ = "feedback"
    __table_args__ = (UniqueConstraint("message_id", name="uq_feedback_message_id"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    message_id: Mapped[str] = mapped_column(ForeignKey("messages.id"), index=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    rating: Mapped[str] = mapped_column(String(20))  # helpful or not_helpful
    comment: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class RefreshToken(Base):
    """Long-lived login sessions. Only a SHA-256 hash of each token is stored."""

    __tablename__ = "refresh_tokens"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
