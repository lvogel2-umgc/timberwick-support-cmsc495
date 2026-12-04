"""
Authors: Jacob Wills-Brennan, Belqis Wahidi

ConversationService: the integration point between chat, the AI, the CRM, and support tickets.

Sending a message:
  1. A repeated client_request_id returns the original reply instead of a duplicate.
  2. The customer message is saved.
  3. If the conversation is already with a support agent, the message is added to the ticket
     and the AI stays out of the way.
  4. Otherwise the AIOrchestrator answers, with the customer's earlier messages (redacted) as
     context and their CRM profile (permitted fields) for personal questions. The AI call runs
     with a timeout; a slow or failing AI gives the customer a safe fallback reply and a ticket
     instead of an error.
  5. If the AI says a person is needed, the EscalationService opens a ticket in the right queue.
"""

import concurrent.futures
import logging
import time
import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Body, Depends, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.ai.orchestrator import AIOrchestrator, AIResult
from app.ai.privacy import redact
from app.articles import article_titles
from app.auth import get_current_user, user_queues
from app.database import get_db
from app.errors import AuthorizationError, ConflictError, NotFoundError
from app.models import Conversation, Message, Ticket, User
from app.presenters import citations_for, conversation_to_out
from app.rate_limit import limit_by_user
from app.schemas import (
    CHAT_EXAMPLES,
    ChatMessageRequest,
    ChatResult,
    ConversationList,
    ConversationOut,
    ConversationSummary,
    EscalateRequest,
    error_responses,
    to_utc_iso,
)
from app.tickets import EscalationService, next_sequence, ticket_reference

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1", tags=["chat"], responses=error_responses(400, 401, 403, 404, 409, 429)
)

FALLBACK_REPLY = (
    "Sorry, I'm having trouble answering right now. I've passed your question to a support agent."
)
AWAITING_AGENT_REPLY = (
    "Thanks, I've added this to your support ticket. An agent will reply here soon."
)
MANUAL_ESCALATION_REPLY = "No problem. I'm connecting you with a support agent."
CONTEXT_MESSAGES = 3


class ConversationService:
    def __init__(
        self,
        db: Session,
        orchestrator: AIOrchestrator,
        crm=None,
        executor: concurrent.futures.Executor | None = None,
        ai_timeout_seconds: float = 25.0,
    ) -> None:
        self._db = db
        self._orchestrator = orchestrator
        self._crm = crm
        self._executor = executor
        self._ai_timeout = ai_timeout_seconds
        self._escalation = EscalationService(db)

    # -- Access ----------------------------------------------------------------------------

    def _load_for_user(self, conversation_id: str, user: User) -> Conversation:
        conversation = self._db.get(Conversation, conversation_id)
        if conversation is None:
            raise NotFoundError("Conversation not found.")
        if user.role == "customer":
            if conversation.customer_id != user.id:
                raise AuthorizationError("You do not have access to this conversation.")
            return conversation
        # Agents may read a conversation only through a ticket in one of their queues.
        queues = user_queues(user)
        has_ticket = self._db.scalar(
            select(Ticket.id).where(
                Ticket.conversation_id == conversation.id, Ticket.queue.in_(queues)
            )
        )
        if not has_ticket:
            raise AuthorizationError("You do not have access to this conversation.")
        return conversation

    # -- AI --------------------------------------------------------------------------------

    def _ask_ai(self, message: str, context: list[str], profile) -> AIResult:
        try:
            if self._executor is None:
                return self._orchestrator.respond(
                    message, sanitized_context=context, customer_scope=profile
                )
            future = self._executor.submit(
                self._orchestrator.respond,
                message,
                sanitized_context=context,
                customer_scope=profile,
            )
            return future.result(timeout=self._ai_timeout)
        except concurrent.futures.TimeoutError:
            logger.error("AI orchestrator timed out after %.1fs; using fallback.", self._ai_timeout)
        except Exception:
            logger.exception("AI orchestrator failed; using fallback reply.")
        return AIResult(FALLBACK_REPLY, 0.0, needs_escalation=True, reason="ai_unavailable")

    def _customer_context(self, conversation: Conversation) -> list[str]:
        earlier = [m.text for m in conversation.messages if m.role == "customer"]
        return [redact(text) for text in earlier[-CONTEXT_MESSAGES:]]

    # -- Results ---------------------------------------------------------------------------

    def _result_from_message(self, reply: Message) -> ChatResult:
        titles = article_titles(self._db, set(reply.cited_article_ids or []))
        return ChatResult(
            conversation_id=reply.conversation_id,
            message_id=reply.id,
            reply=reply.text,
            confidence=reply.confidence or 0.0,
            cited_article_ids=list(reply.cited_article_ids or []),
            escalated=bool(reply.escalated),
            ticket_id=reply.ticket_id,
            citations=citations_for(titles, reply.cited_article_ids),
            generated_by=reply.generated_by,
            awaiting_agent=reply.generated_by == "handoff",
        )

    def _find_duplicate(self, user: User, client_request_id: str) -> ChatResult | None:
        original = self._db.scalar(
            select(Message).where(Message.client_request_id == client_request_id)
        )
        if original is None:
            return None
        if original.conversation.customer_id != user.id:
            raise ConflictError("client_request_id has already been used.")
        reply = self._db.scalar(select(Message).where(Message.reply_to_id == original.id))
        if reply is None:
            raise ConflictError("The original request is still being processed.")
        return self._result_from_message(reply)

    # -- Operations ------------------------------------------------------------------------

    def send_message(
        self,
        user: User,
        message: str,
        conversation_id: str | None,
        client_request_id: str | None = None,
    ) -> ChatResult:
        if user.role != "customer":
            raise AuthorizationError("Only customers can send chat messages.")
        if client_request_id:
            duplicate = self._find_duplicate(user, client_request_id)
            if duplicate is not None:
                return duplicate

        if conversation_id is None:
            conversation = Conversation(customer_id=user.id, title=message[:120])
            self._db.add(conversation)
            self._db.flush()
        else:
            conversation = self._load_for_user(conversation_id, user)

        context = self._customer_context(conversation)
        sequence = next_sequence(self._db, conversation.id)
        customer_message = Message(
            conversation_id=conversation.id,
            role="customer",
            text=message,
            sequence=sequence,
            client_request_id=client_request_id,
        )
        self._db.add(customer_message)
        self._db.flush()

        open_ticket = self._escalation.open_ticket_for(conversation.id)
        if open_ticket is not None:
            reply = Message(
                conversation_id=conversation.id,
                role="assistant",
                text=AWAITING_AGENT_REPLY,
                sequence=sequence + 1,
                reply_to_id=customer_message.id,
                escalated=True,
                ticket_id=open_ticket.id,
                generated_by="handoff",
                confidence=0.0,
            )
        else:
            reply = self._answer(user, conversation, customer_message, context, sequence + 1)

        self._db.add(reply)
        conversation.updated_at = datetime.now(UTC)
        try:
            self._db.commit()
        except IntegrityError:
            # Two retries with the same client_request_id raced; return the winner's reply.
            self._db.rollback()
            if client_request_id:
                duplicate = self._find_duplicate(user, client_request_id)
                if duplicate is not None:
                    return duplicate
            raise
        return self._result_from_message(reply)

    def _answer(
        self,
        user: User,
        conversation: Conversation,
        customer_message: Message,
        context: list[str],
        sequence: int,
    ) -> Message:
        profile = self._crm.get_profile(user.email) if self._crm else None
        started = time.perf_counter()
        result = self._ask_ai(customer_message.text, context, profile)
        latency_ms = round((time.perf_counter() - started) * 1000, 2)

        reply_text = result.reply
        ticket_id = None
        if result.needs_escalation:
            ticket = self._escalation.create_ticket(
                conversation,
                result.reason or "low_confidence",
                customer_message.text,
                queue=result.queue,
                priority=result.priority,
            )
            conversation.status = "escalated"
            ticket_id = ticket.id
            reply_text = f"{reply_text} Your ticket number is {ticket_reference(ticket.id)}."

        return Message(
            conversation_id=conversation.id,
            role="assistant",
            text=reply_text,
            sequence=sequence,
            reply_to_id=customer_message.id,
            confidence=result.confidence,
            cited_article_ids=result.cited_article_ids,
            escalated=result.needs_escalation,
            escalation_reason=result.reason,
            ticket_id=ticket_id,
            intent=result.intent,
            generated_by=result.generated_by,
            latency_ms=latency_ms,
        )

    def escalate(self, user: User, conversation_id: str, note: str | None) -> ChatResult:
        """The customer pressed "Talk to a person"."""
        if user.role != "customer":
            raise AuthorizationError("Only customers can request an agent.")
        conversation = self._load_for_user(conversation_id, user)
        existing = self._escalation.open_ticket_for(conversation.id)
        summary = note or conversation.title or "Customer asked for an agent."
        ticket = existing or self._escalation.create_ticket(
            conversation,
            "customer_requested_agent",
            summary,
            queue=self._orchestrator.suggest_queue(self._customer_context(conversation)),
        )
        conversation.status = "escalated"
        text = (
            AWAITING_AGENT_REPLY
            if existing
            else f"{MANUAL_ESCALATION_REPLY} Your ticket number is {ticket_reference(ticket.id)}."
        )
        reply = Message(
            conversation_id=conversation.id,
            role="assistant",
            text=text,
            sequence=next_sequence(self._db, conversation.id),
            escalated=True,
            escalation_reason="customer_requested_agent",
            ticket_id=ticket.id,
            generated_by="rules",
            confidence=0.0,
        )
        self._db.add(reply)
        conversation.updated_at = datetime.now(UTC)
        self._db.commit()
        return self._result_from_message(reply)

    def list_conversations(self, user: User) -> ConversationList:
        if user.role != "customer":
            raise AuthorizationError("Only customers have a conversation list.")
        conversations = self._db.scalars(
            select(Conversation)
            .where(Conversation.customer_id == user.id)
            .order_by(Conversation.created_at.desc())
            .limit(50)
        )
        items = []
        for conversation in conversations:
            last = conversation.messages[-1].text if conversation.messages else None
            items.append(
                ConversationSummary(
                    id=conversation.id,
                    title=conversation.title,
                    status=conversation.status,
                    updated_at=to_utc_iso(conversation.updated_at or conversation.created_at),
                    last_message=last[:160] if last else None,
                )
            )
        items.sort(key=lambda item: item.updated_at or "", reverse=True)
        return ConversationList(items=items)

    def get_conversation(self, user: User, conversation_id: str) -> ConversationOut:
        conversation = self._load_for_user(conversation_id, user)
        return conversation_to_out(self._db, conversation)


def get_conversation_service(request: Request, db: Session = Depends(get_db)):
    state = request.app.state
    return ConversationService(
        db,
        state.orchestrator,
        crm=state.crm,
        executor=state.ai_executor,
        ai_timeout_seconds=state.settings.ai_timeout_seconds,
    )


@router.post("/chat/messages", response_model=ChatResult)
def send_message(
    body: Annotated[ChatMessageRequest, Body(openapi_examples=CHAT_EXAMPLES)],
    request: Request,
    user: User = Depends(get_current_user),
    service: ConversationService = Depends(get_conversation_service),
) -> ChatResult:
    limit_by_user(request, "chat", user.id, request.app.state.settings.chat_rate_limit)
    conversation_id = str(body.conversation_id) if body.conversation_id else None
    request_id = str(body.client_request_id) if body.client_request_id else None
    return service.send_message(user, body.message, conversation_id, request_id)


@router.get("/conversations", response_model=ConversationList)
def list_conversations(
    user: User = Depends(get_current_user),
    service: ConversationService = Depends(get_conversation_service),
) -> ConversationList:
    """The customer's conversations, most recently active first."""
    return service.list_conversations(user)


@router.get("/conversations/{conversation_id}", response_model=ConversationOut)
def get_conversation(
    conversation_id: uuid.UUID,
    user: User = Depends(get_current_user),
    service: ConversationService = Depends(get_conversation_service),
) -> ConversationOut:
    return service.get_conversation(user, str(conversation_id))


@router.post("/conversations/{conversation_id}/escalate", response_model=ChatResult)
def escalate_conversation(
    conversation_id: uuid.UUID,
    body: EscalateRequest | None = None,
    user: User = Depends(get_current_user),
    service: ConversationService = Depends(get_conversation_service),
) -> ChatResult:
    """Hand the conversation to a support agent (the "Talk to a person" button)."""
    return service.escalate(user, str(conversation_id), body.note if body else None)
