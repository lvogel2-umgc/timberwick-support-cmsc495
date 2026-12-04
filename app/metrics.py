"""
Author: Jacob Wills-Brennan

Support metrics for the agent dashboard: how much the AI resolves on its own, why it hands
conversations off, how fast it answers, how customers rate its answers, and how quickly
agents resolve tickets.

Metrics are computed from the database on request. That is fine at demo and small-team scale;
a production deployment would precompute them (see TECH_DEBT.md).
"""

import statistics
from collections import Counter
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth import require_agent
from app.database import get_db
from app.models import Article, Conversation, Feedback, Message, Ticket, User
from app.schemas import MetricsOut, error_responses

router = APIRouter(
    prefix="/api/v1/agent", tags=["metrics"], responses=error_responses(400, 401, 403)
)

# Assistant messages that are not AI answers: hand-off notes and system notices.
NON_AI_SOURCES = ("handoff", "system")


def _percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return round(ordered[int(fraction * (len(ordered) - 1))], 2)


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def compute_metrics(db: Session, days: int, ai_mode: str, threshold: float) -> MetricsOut:
    since = datetime.now(UTC) - timedelta(days=days)
    messages = list(db.scalars(select(Message).where(Message.created_at >= since)))
    ai_replies = [
        m
        for m in messages
        if m.role == "assistant" and (m.generated_by or "") not in NON_AI_SOURCES
    ]
    escalated = [m for m in ai_replies if m.escalated]
    answered = [m for m in ai_replies if not m.escalated]
    confidences = [m.confidence for m in answered if m.confidence is not None]
    latencies = [m.latency_ms for m in ai_replies if m.latency_ms is not None]

    tickets = list(db.scalars(select(Ticket).where(Ticket.created_at >= since)))
    resolution_minutes = [
        (_as_utc(t.resolved_at) - _as_utc(t.created_at)).total_seconds() / 60
        for t in tickets
        if t.resolved_at is not None
    ]

    ratings = Counter(db.scalars(select(Feedback.rating).where(Feedback.created_at >= since)))
    rated = ratings["helpful"] + ratings["not_helpful"]
    article_counts = dict(
        db.execute(select(Article.status, func.count()).group_by(Article.status)).all()
    )

    return MetricsOut(
        period_days=days,
        conversations=db.scalar(
            select(func.count()).select_from(Conversation).where(Conversation.created_at >= since)
        )
        or 0,
        customer_messages=sum(1 for m in messages if m.role == "customer"),
        ai_replies=len(ai_replies),
        agent_replies=sum(1 for m in messages if m.role == "agent"),
        automation_rate=round(len(answered) / len(ai_replies), 4) if ai_replies else 0.0,
        escalation_rate=round(len(escalated) / len(ai_replies), 4) if ai_replies else 0.0,
        escalations_by_reason=dict(Counter(m.escalation_reason or "legacy" for m in escalated)),
        tickets_by_status=dict(Counter(t.status for t in tickets)),
        tickets_by_queue=dict(Counter(t.queue for t in tickets)),
        average_confidence=round(statistics.fmean(confidences), 4) if confidences else None,
        feedback_helpful=ratings["helpful"],
        feedback_not_helpful=ratings["not_helpful"],
        helpful_rate=round(ratings["helpful"] / rated, 4) if rated else None,
        latency_ms_p50=_percentile(latencies, 0.5),
        latency_ms_p95=_percentile(latencies, 0.95),
        median_resolution_minutes=round(statistics.median(resolution_minutes), 1)
        if resolution_minutes
        else None,
        replies_by_source=dict(Counter(m.generated_by or "legacy" for m in ai_replies)),
        approved_articles=article_counts.get("approved", 0),
        draft_articles=article_counts.get("draft", 0),
        ai_mode=ai_mode,
        confidence_threshold=threshold,
    )


@router.get("/metrics", response_model=MetricsOut)
def metrics(
    request: Request,
    days: int = Query(default=30, ge=1, le=365),
    agent: User = Depends(require_agent),
    db: Session = Depends(get_db),
) -> MetricsOut:
    orchestrator = request.app.state.orchestrator
    return compute_metrics(db, days, orchestrator.generator_name, orchestrator.threshold)
