"""
Authors: Jacob Wills-Brennan, Luke Vogel

Turns database rows into API responses that more than one module needs: conversation
transcripts (customer chat and the agent ticket view) and tickets.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.articles import article_titles
from app.models import Conversation, Feedback, Message, Ticket
from app.schemas import Citation, ConversationOut, CustomerRef, MessageOut, TicketOut, to_utc_iso


def latest_ticket(db: Session, conversation_id: str) -> Ticket | None:
    """The conversation's unresolved ticket, or else its most recent one."""
    tickets = list(
        db.scalars(
            select(Ticket)
            .where(Ticket.conversation_id == conversation_id)
            .order_by(Ticket.created_at.desc())
        )
    )
    open_ticket = next((ticket for ticket in tickets if ticket.status != "resolved"), None)
    return open_ticket or (tickets[0] if tickets else None)


def citations_for(titles: dict[str, str], article_ids: list[str] | None) -> list[Citation]:
    return [
        Citation(article_id=article_id, title=titles[article_id])
        for article_id in article_ids or []
        if article_id in titles
    ]


def message_to_out(
    message: Message, titles: dict[str, str], ratings: dict[str, str] | None = None
) -> MessageOut:
    author_name = None
    if message.role == "agent" and message.author is not None:
        author_name = message.author.display_name or "Support agent"
    return MessageOut(
        message_id=message.id,
        role=message.role,
        text=message.text,
        timestamp=to_utc_iso(message.created_at),
        confidence=message.confidence,
        citations=citations_for(titles, message.cited_article_ids),
        escalated=bool(message.escalated),
        author_name=author_name,
        feedback=(ratings or {}).get(message.id),
        generated_by=message.generated_by,
    )


def conversation_to_out(db: Session, conversation: Conversation) -> ConversationOut:
    messages = conversation.messages
    cited = {article_id for m in messages for article_id in (m.cited_article_ids or [])}
    titles = article_titles(db, cited)
    assistant_ids = [m.id for m in messages if m.role == "assistant"]
    ratings = {}
    if assistant_ids:
        rows = db.execute(
            select(Feedback.message_id, Feedback.rating).where(
                Feedback.message_id.in_(assistant_ids)
            )
        )
        ratings = {row.message_id: row.rating for row in rows}
    ticket = latest_ticket(db, conversation.id)
    return ConversationOut(
        id=conversation.id,
        status=conversation.status,
        title=conversation.title,
        messages=[message_to_out(m, titles, ratings) for m in messages],
        ticket_id=ticket.id if ticket else None,
        ticket_status=ticket.status if ticket else None,
    )


def ticket_to_out(ticket: Ticket) -> TicketOut:
    customer = ticket.conversation.customer if ticket.conversation else None
    agent = ticket.assigned_agent
    return TicketOut(
        ticket_id=ticket.id,
        conversation_id=ticket.conversation_id,
        reason=ticket.reason,
        summary=ticket.summary,
        status=ticket.status,
        assigned_agent_id=ticket.assigned_agent_id,
        created_at=to_utc_iso(ticket.created_at),
        updated_at=to_utc_iso(ticket.updated_at),
        queue=ticket.queue or "general",
        priority=ticket.priority or "normal",
        resolved_at=to_utc_iso(ticket.resolved_at),
        assigned_agent_name=(agent.display_name or agent.email) if agent else None,
        customer=CustomerRef(
            customer_id=customer.id, display_name=customer.display_name, email=customer.email
        )
        if customer
        else None,
    )
