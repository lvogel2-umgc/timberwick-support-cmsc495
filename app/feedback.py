"""
Author: Belqis Wahidi

Answer feedback: customers rate AI replies as helpful or not helpful.

Ratings feed the agent dashboard (helpful rate) and the review loop: agents can see which
answers customers found unhelpful and improve the matching articles in the knowledge base.
One rating per reply; rating again replaces the earlier rating.
"""

import uuid

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import require_customer
from app.database import get_db
from app.errors import AuthorizationError, InvalidInputError, NotFoundError
from app.models import Feedback, Message, User
from app.schemas import FeedbackOut, FeedbackRequest, error_responses

router = APIRouter(
    prefix="/api/v1", tags=["feedback"], responses=error_responses(400, 401, 403, 404)
)


@router.put("/messages/{message_id}/feedback", response_model=FeedbackOut)
def rate_message(
    message_id: uuid.UUID,
    body: FeedbackRequest,
    customer: User = Depends(require_customer),
    db: Session = Depends(get_db),
) -> FeedbackOut:
    message = db.get(Message, str(message_id))
    if message is None:
        raise NotFoundError("Message not found.")
    if message.conversation.customer_id != customer.id:
        raise AuthorizationError("You can only rate replies in your own conversations.")
    if message.role != "assistant":
        raise InvalidInputError("Only AI replies can be rated.")

    feedback = db.scalar(select(Feedback).where(Feedback.message_id == message.id))
    if feedback is None:
        feedback = Feedback(message_id=message.id, customer_id=customer.id)
        db.add(feedback)
    feedback.rating = body.rating
    feedback.comment = body.comment.strip() if body.comment else None
    db.commit()
    return FeedbackOut(message_id=message.id, rating=feedback.rating, comment=feedback.comment)
