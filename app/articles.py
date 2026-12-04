"""
Author: Belqis Wahidi

Knowledge base management: articles live in the database with a review workflow.

* Any agent can draft a new article or propose an edit to an approved one. An edit becomes a
  new draft that points at the article it replaces, so the live answer does not change until
  the edit is reviewed.
* Only an admin (support lead) can approve, and never their own draft (two-person review).
  Approving an edit archives the article it replaces.
* Approving or archiving reloads the AI's search index and recalibrates confidence right away,
  with no restart.

On first startup the approved articles are imported from data/knowledge_base.json.
"""

import json
import logging
from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.orchestrator import AIOrchestrator
from app.ai.retriever import Article as KnowledgeArticle
from app.auth import require_admin, require_agent
from app.database import get_db
from app.errors import AuthorizationError, ConflictError, NotFoundError
from app.models import Article, User
from app.schemas import (
    ArticleCreateRequest,
    ArticleList,
    ArticleOut,
    ArticleStatus,
    ArticleUpdateRequest,
    HelpArticle,
    HelpArticleList,
    error_responses,
    to_utc_iso,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1/agent/articles",
    tags=["knowledge base"],
    responses=error_responses(400, 401, 403, 404, 409),
)
help_router = APIRouter(prefix="/api/v1/help", tags=["help center"])


def to_knowledge_article(article: Article) -> KnowledgeArticle:
    return KnowledgeArticle(
        article_id=article.id,
        title=article.title,
        body=article.body,
        questions=tuple(article.questions or ()),
        category=article.category,
    )


def import_articles_if_empty(db: Session, path: str | Path) -> int:
    """Load the approved starter articles from JSON the first time the app runs."""
    if db.scalar(select(func.count()).select_from(Article)):
        return 0
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    now = datetime.now(UTC)
    for item in data["articles"]:
        db.add(
            Article(
                id=item["article_id"],
                title=item["title"],
                body=item["body"],
                category=item.get("category", "general"),
                questions=list(item.get("questions", [])),
                status="approved",
                approved_at=now,
            )
        )
    db.commit()
    logger.info("Imported %d approved articles from %s.", len(data["articles"]), path)
    return len(data["articles"])


def approved_articles(db: Session) -> list[KnowledgeArticle]:
    rows = db.scalars(select(Article).where(Article.status == "approved").order_by(Article.title))
    return [to_knowledge_article(row) for row in rows]


def article_titles(db: Session, article_ids: set[str]) -> dict[str, str]:
    """Titles for cited articles, including archived ones, so old citations still render."""
    if not article_ids:
        return {}
    rows = db.execute(select(Article.id, Article.title).where(Article.id.in_(article_ids)))
    return {row.id: row.title for row in rows}


def _user_name(db: Session, user_id: str | None) -> str | None:
    if user_id is None:
        return None
    user = db.get(User, user_id)
    return (user.display_name or user.email) if user else None


def article_to_out(db: Session, article: Article) -> ArticleOut:
    return ArticleOut(
        article_id=article.id,
        title=article.title,
        body=article.body,
        category=article.category,
        questions=list(article.questions or []),
        status=article.status,
        supersedes_id=article.supersedes_id,
        created_by_name=_user_name(db, article.created_by_id),
        approved_by_name=_user_name(db, article.approved_by_id),
        updated_at=to_utc_iso(article.updated_at),
        approved_at=to_utc_iso(article.approved_at),
    )


class KnowledgeBaseService:
    def __init__(self, db: Session, orchestrator: AIOrchestrator) -> None:
        self._db = db
        self._orchestrator = orchestrator

    def _get(self, article_id: str) -> Article:
        article = self._db.get(Article, article_id)
        if article is None:
            raise NotFoundError("Article not found.")
        return article

    def _reload_index(self) -> None:
        self._orchestrator.reload(approved_articles(self._db))

    def list(self, status: str | None) -> list[Article]:
        query = select(Article).order_by(Article.updated_at.desc())
        if status is not None:
            query = query.where(Article.status == status)
        return list(self._db.scalars(query))

    def create(self, body: ArticleCreateRequest, author: User) -> Article:
        article = Article(
            title=body.title.strip(),
            body=body.body.strip(),
            category=body.category,
            questions=body.questions,
            status="draft",
            created_by_id=author.id,
        )
        self._db.add(article)
        self._db.commit()
        return article

    def update(self, article_id: str, body: ArticleUpdateRequest, editor: User) -> Article:
        article = self._get(article_id)
        changes = body.model_dump(exclude_none=True)
        if article.status == "archived":
            raise ConflictError("Archived articles cannot be edited.", code="invalid_transition")

        if article.status == "draft":
            if editor.role != "admin" and article.created_by_id != editor.id:
                raise AuthorizationError("Only the author or an admin can edit this draft.")
            for field, value in changes.items():
                setattr(article, field, value.strip() if isinstance(value, str) else value)
            self._db.commit()
            return article

        # Editing an approved article creates a draft that replaces it once approved.
        existing = self._db.scalar(
            select(Article).where(Article.supersedes_id == article.id, Article.status == "draft")
        )
        if existing is not None:
            raise ConflictError(
                "This article already has a pending edit. Edit that draft instead.",
                code="pending_edit_exists",
            )
        draft = Article(
            title=changes.get("title", article.title).strip(),
            body=changes.get("body", article.body).strip(),
            category=changes.get("category", article.category),
            questions=changes.get("questions", list(article.questions or [])),
            status="draft",
            supersedes_id=article.id,
            created_by_id=editor.id,
        )
        self._db.add(draft)
        self._db.commit()
        return draft

    def approve(self, article_id: str, reviewer: User) -> Article:
        article = self._get(article_id)
        if article.status != "draft":
            raise ConflictError("Only drafts can be approved.", code="invalid_transition")
        if article.created_by_id == reviewer.id:
            raise AuthorizationError("You cannot approve your own draft (two-person review).")

        now = datetime.now(UTC)
        if article.supersedes_id:
            replaced = self._db.get(Article, article.supersedes_id)
            if replaced is not None and replaced.status == "approved":
                replaced.status = "archived"
        article.status = "approved"
        article.approved_by_id = reviewer.id
        article.approved_at = now
        self._db.commit()
        self._reload_index()
        return article

    def archive(self, article_id: str) -> Article:
        article = self._get(article_id)
        if article.status == "archived":
            raise ConflictError("Article is already archived.", code="invalid_transition")
        if article.status == "approved":
            approved_count = self._db.scalar(
                select(func.count()).select_from(Article).where(Article.status == "approved")
            )
            if approved_count <= 1:
                raise ConflictError("The knowledge base must keep at least one approved article.")
        was_approved = article.status == "approved"
        article.status = "archived"
        self._db.commit()
        if was_approved:
            self._reload_index()
        return article


def get_kb_service(request: Request, db: Session = Depends(get_db)) -> KnowledgeBaseService:
    return KnowledgeBaseService(db, request.app.state.orchestrator)


@router.get("", response_model=ArticleList)
def list_articles(
    status: ArticleStatus | None = None,
    agent: User = Depends(require_agent),
    service: KnowledgeBaseService = Depends(get_kb_service),
    db: Session = Depends(get_db),
) -> ArticleList:
    return ArticleList(items=[article_to_out(db, a) for a in service.list(status)])


@router.post("", response_model=ArticleOut, status_code=201)
def create_article(
    body: ArticleCreateRequest,
    agent: User = Depends(require_agent),
    service: KnowledgeBaseService = Depends(get_kb_service),
    db: Session = Depends(get_db),
) -> ArticleOut:
    return article_to_out(db, service.create(body, agent))


@router.patch("/{article_id}", response_model=ArticleOut)
def update_article(
    article_id: str,
    body: ArticleUpdateRequest,
    agent: User = Depends(require_agent),
    service: KnowledgeBaseService = Depends(get_kb_service),
    db: Session = Depends(get_db),
) -> ArticleOut:
    return article_to_out(db, service.update(article_id, body, agent))


@router.post("/{article_id}/approve", response_model=ArticleOut)
def approve_article(
    article_id: str,
    admin: User = Depends(require_admin),
    service: KnowledgeBaseService = Depends(get_kb_service),
    db: Session = Depends(get_db),
) -> ArticleOut:
    return article_to_out(db, service.approve(article_id, admin))


@router.post("/{article_id}/archive", response_model=ArticleOut)
def archive_article(
    article_id: str,
    admin: User = Depends(require_admin),
    service: KnowledgeBaseService = Depends(get_kb_service),
    db: Session = Depends(get_db),
) -> ArticleOut:
    return article_to_out(db, service.archive(article_id))


@help_router.get("/config")
def help_config(request: Request) -> dict:
    """Public settings the web UI needs before login."""
    settings = request.app.state.settings
    return {
        "version": request.app.version,
        "ai_mode": request.app.state.orchestrator.generator_name,
        "show_demo_accounts": not settings.is_production,
    }


@help_router.get("/articles", response_model=HelpArticleList)
def help_articles(db: Session = Depends(get_db)) -> HelpArticleList:
    """Public help center: every approved article. No login needed."""
    rows = db.scalars(select(Article).where(Article.status == "approved").order_by(Article.title))
    return HelpArticleList(
        items=[
            HelpArticle(article_id=a.id, title=a.title, category=a.category, body=a.body)
            for a in rows
        ]
    )
