"""
Author: Jacob Wills-Brennan

EscalationService and the agent ticket endpoints.

Tickets are created when the AI hands a conversation to a person. Each ticket is routed to a
queue (orders, returns, products, accounts, or general) and given a priority. Agents only see
and work tickets in their own queues (least privilege); admins see every queue. Agents reply to
the customer inside the same conversation, and move tickets through open, assigned, and
resolved. Resolving a ticket hands the conversation back to the AI.
"""

import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Body, Depends, Query, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth import require_agent, user_queues
from app.crm import CustomerProfile
from app.database import get_db
from app.errors import AuthorizationError, ConflictError, InvalidInputError, NotFoundError
from app.models import Conversation, Message, Ticket, User
from app.presenters import conversation_to_out, ticket_to_out
from app.schemas import (
    TICKET_UPDATE_EXAMPLES,
    AgentReplyRequest,
    CustomerProfileOut,
    MessageOut,
    OrderOut,
    TicketDetail,
    TicketList,
    TicketOut,
    TicketQueue,
    TicketStatus,
    TicketUpdateRequest,
    error_responses,
    to_utc_iso,
)

router = APIRouter(
    prefix="/api/v1/agent/tickets",
    tags=["agent tickets"],
    responses=error_responses(400, 401, 403, 404, 409),
)

ALLOWED_TRANSITIONS = {
    "open": {"assigned", "resolved"},
    "assigned": {"open", "resolved"},
    "resolved": set(),
}
RESOLVED_NOTE = (
    "Your support ticket has been resolved. If you need anything else, just ask here and I'll help."
)


def ticket_reference(ticket_id: str) -> str:
    """Short ticket number shown to customers and agents (first 8 hex digits, upper case)."""
    return ticket_id[:8].upper()


def next_sequence(db: Session, conversation_id: str) -> int:
    current = db.scalar(
        select(func.max(Message.sequence)).where(Message.conversation_id == conversation_id)
    )
    return (current or 0) + 1


def profile_to_out(profile: CustomerProfile | None) -> CustomerProfileOut | None:
    if profile is None:
        return None
    return CustomerProfileOut(
        display_name=profile.display_name,
        member_since=profile.member_since,
        rewards_tier=profile.rewards.tier if profile.rewards else None,
        rewards_points=profile.rewards.points if profile.rewards else None,
        orders=[
            OrderOut(
                order_number=o.order_number,
                status=o.status,
                placed_on=o.placed_on,
                carrier=o.carrier,
                tracking_number=o.tracking_number,
                estimated_delivery=o.estimated_delivery,
                items=list(o.items),
            )
            for o in profile.orders
        ],
    )


class EscalationService:
    def __init__(self, db: Session) -> None:
        self._db = db

    def create_ticket(
        self,
        conversation: Conversation,
        reason: str,
        summary: str,
        queue: str = "general",
        priority: str = "normal",
    ) -> Ticket:
        """Create a ticket, or return the conversation's existing unresolved ticket."""
        existing = self.open_ticket_for(conversation.id)
        if existing is not None:
            if priority == "high" and existing.priority != "high":
                existing.priority = "high"
            return existing

        ticket = Ticket(
            conversation_id=conversation.id,
            reason=reason,
            summary=summary[:255],
            queue=queue,
            priority=priority,
        )
        self._db.add(ticket)
        self._db.flush()
        return ticket

    def open_ticket_for(self, conversation_id: str) -> Ticket | None:
        return self._db.scalar(
            select(Ticket).where(
                Ticket.conversation_id == conversation_id, Ticket.status != "resolved"
            )
        )

    def _get_for_agent(self, ticket_id: str, agent: User) -> Ticket:
        ticket = self._db.get(Ticket, ticket_id)
        if ticket is None:
            raise NotFoundError("Ticket not found.")
        if ticket.queue not in user_queues(agent):
            raise AuthorizationError("This ticket is in a queue you do not work.")
        return ticket

    def list_tickets(
        self, agent: User, status: str | None, queue: str | None, limit: int
    ) -> list[Ticket]:
        allowed = user_queues(agent)
        if queue is not None:
            if queue not in allowed:
                raise AuthorizationError("You do not work this queue.")
            allowed = [queue]
        query = (
            select(Ticket)
            .where(Ticket.queue.in_(allowed))
            .order_by(Ticket.created_at.desc())
            .limit(limit)
        )
        if status is not None:
            query = query.where(Ticket.status == status)
        return list(self._db.scalars(query))

    def get_detail(self, ticket_id: str, agent: User, crm) -> TicketDetail:
        ticket = self._get_for_agent(ticket_id, agent)
        conversation = ticket.conversation
        customer = conversation.customer
        return TicketDetail(
            ticket=ticket_to_out(ticket),
            conversation=conversation_to_out(self._db, conversation),
            customer_profile=profile_to_out(crm.get_profile(customer.email)),
        )

    def update_ticket(
        self,
        ticket_id: str,
        status: str,
        assigned_agent_id: str | None,
        acting_agent: User,
        queue: str | None = None,
    ) -> Ticket:
        ticket = self._get_for_agent(ticket_id, acting_agent)

        if status != ticket.status and status not in ALLOWED_TRANSITIONS[ticket.status]:
            raise InvalidInputError(
                f"Cannot change a ticket from {ticket.status} to {status}.",
                code="invalid_transition",
            )

        if queue is not None and queue != ticket.queue:
            if status != "open":
                raise InvalidInputError("Moving a ticket to another queue must set status to open.")
            ticket.queue = queue

        if status == "assigned":
            agent_id = assigned_agent_id or acting_agent.id
            agent = self._db.get(User, agent_id)
            if agent is None or agent.role not in ("agent", "admin"):
                raise InvalidInputError("assigned_agent_id must belong to an agent.")
            if ticket.queue not in user_queues(agent):
                raise InvalidInputError("That agent does not work this ticket's queue.")
            ticket.assigned_agent_id = agent_id
        elif status == "open":
            ticket.assigned_agent_id = None

        if status == "resolved" and ticket.status != "resolved":
            ticket.resolved_at = datetime.now(UTC)
            conversation = ticket.conversation
            conversation.status = "open"
            self._db.add(
                Message(
                    conversation_id=conversation.id,
                    role="assistant",
                    text=RESOLVED_NOTE,
                    sequence=next_sequence(self._db, conversation.id),
                    generated_by="system",
                    ticket_id=ticket.id,
                )
            )

        ticket.status = status
        self._db.commit()
        return ticket

    def reply(self, ticket_id: str, text: str, agent: User) -> Message:
        ticket = self._get_for_agent(ticket_id, agent)
        if ticket.status == "resolved":
            raise ConflictError("This ticket is resolved.", code="invalid_transition")
        if ticket.status == "open":
            # Replying to an open ticket claims it.
            ticket.status = "assigned"
            ticket.assigned_agent_id = agent.id
        message = Message(
            conversation_id=ticket.conversation_id,
            role="agent",
            text=text,
            author_id=agent.id,
            ticket_id=ticket.id,
            sequence=next_sequence(self._db, ticket.conversation_id),
        )
        self._db.add(message)
        ticket.updated_at = datetime.now(UTC)
        ticket.conversation.updated_at = datetime.now(UTC)
        self._db.commit()
        return message


@router.get("", response_model=TicketList)
def list_tickets(
    status: TicketStatus | None = None,
    queue: TicketQueue | None = None,
    limit: int = Query(default=50, ge=1, le=100),
    agent: User = Depends(require_agent),
    db: Session = Depends(get_db),
) -> TicketList:
    tickets = EscalationService(db).list_tickets(agent, status, queue, limit)
    return TicketList(items=[ticket_to_out(ticket) for ticket in tickets])


@router.get("/{ticket_id}", response_model=TicketDetail)
def get_ticket(
    ticket_id: uuid.UUID,
    request: Request,
    agent: User = Depends(require_agent),
    db: Session = Depends(get_db),
) -> TicketDetail:
    """The ticket, the full conversation, and the customer's CRM profile (permitted fields)."""
    return EscalationService(db).get_detail(str(ticket_id), agent, request.app.state.crm)


@router.patch("/{ticket_id}", response_model=TicketOut)
def update_ticket(
    ticket_id: uuid.UUID,
    body: Annotated[TicketUpdateRequest, Body(openapi_examples=TICKET_UPDATE_EXAMPLES)],
    agent: User = Depends(require_agent),
    db: Session = Depends(get_db),
) -> TicketOut:
    assigned = str(body.assigned_agent_id) if body.assigned_agent_id else None
    ticket = EscalationService(db).update_ticket(
        str(ticket_id), body.status, assigned, agent, body.queue
    )
    return ticket_to_out(ticket)


@router.post("/{ticket_id}/messages", response_model=MessageOut, status_code=201)
def reply_to_ticket(
    ticket_id: uuid.UUID,
    body: AgentReplyRequest,
    agent: User = Depends(require_agent),
    db: Session = Depends(get_db),
) -> MessageOut:
    """Send a reply to the customer. It appears in their chat right away."""
    message = EscalationService(db).reply(str(ticket_id), body.text, agent)
    return MessageOut(
        message_id=message.id,
        role="agent",
        text=message.text,
        timestamp=to_utc_iso(message.created_at),
        author_name=agent.display_name or "Support agent",
    )
