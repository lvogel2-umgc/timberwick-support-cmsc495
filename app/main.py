"""
Authors: Jacob Wills-Brennan, Luke Vogel

Creates the FastAPI application and connects every module: settings, database and migrations,
error handling, security headers, rate limiting, authentication, the knowledge base, the AI
orchestrator, the CRM adapter, chat, feedback, agent tickets, metrics, and the web UI.

Run locally with:  uvicorn app.main:create_app --factory --reload
Then open http://127.0.0.1:8000 for the web app or http://127.0.0.1:8000/docs for the API.
"""

import logging
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app import articles, auth, conversations, feedback, metrics, tickets
from app.ai.orchestrator import AIOrchestrator
from app.config import APP_VERSION, Settings, load_settings
from app.crm import DemoCRMAdapter
from app.database import check_database, make_engine, make_session_factory, setup_database
from app.errors import register_error_handling, remove_unused_validation_docs
from app.rate_limit import RateLimiter
from app.security import register_security

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger(__name__)

WEB_DIR = Path(__file__).resolve().parent / "web"

DESCRIPTION = """
AI customer service platform for Timberwick Outfitters.

Customers chat with an AI that answers from an approved knowledge base and their own order
details. Anything the AI cannot answer confidently becomes a support ticket for a human agent.

**Try it:** log in with `POST /api/v1/auth/login` (demo accounts are prefilled), copy the
`access_token`, click **Authorize**, and paste it. The web app is at [/](/).
"""


def create_app(settings: Settings | None = None, database_url: str | None = None) -> FastAPI:
    settings = settings or load_settings()
    if database_url is not None:
        settings = replace(settings, database_url=database_url)

    engine = make_engine(settings.database_url)
    setup_database(engine, settings.database_url, settings.auto_migrate)
    session_factory = make_session_factory(engine)

    # The approved knowledge base lives in the database; seed it from JSON on first run.
    with session_factory() as session:
        articles.import_articles_if_empty(session, settings.knowledge_base_path)
        approved = articles.approved_articles(session)
    orchestrator = AIOrchestrator.from_settings(settings, approved)
    ai_executor = ThreadPoolExecutor(max_workers=8, thread_name_prefix="ai")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        logger.info(
            "Timberwick Support %s started: %d approved articles, AI reply mode '%s'.",
            APP_VERSION,
            orchestrator.retriever.article_count,
            orchestrator.generator_name,
        )
        yield
        # Finish in-flight AI calls and close pooled database connections on shutdown.
        ai_executor.shutdown(wait=True, cancel_futures=True)
        engine.dispose()

    app = FastAPI(
        title="Timberwick Outfitters Support API",
        version=APP_VERSION,
        description=DESCRIPTION,
        lifespan=lifespan,
    )

    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.orchestrator = orchestrator
    app.state.crm = DemoCRMAdapter.from_json(settings.crm_data_path)
    app.state.ai_executor = ai_executor
    app.state.rate_limiter = RateLimiter()

    register_error_handling(app)
    register_security(app)
    remove_unused_validation_docs(app)
    for module in (auth, conversations, feedback, tickets, articles, metrics):
        app.include_router(module.router)
    app.include_router(articles.help_router)

    @app.get("/health", tags=["health"])
    def health():
        database_ok = check_database(engine)
        body = {
            "status": "ok" if database_ok else "degraded",
            "version": APP_VERSION,
            "database": "ok" if database_ok else "unavailable",
            "ai_mode": orchestrator.generator_name,
            "approved_articles": orchestrator.retriever.article_count,
        }
        return JSONResponse(body, status_code=200 if database_ok else 503)

    app.mount("/static", StaticFiles(directory=WEB_DIR / "static"), name="static")

    @app.get("/", include_in_schema=False)
    def web_app() -> FileResponse:
        return FileResponse(WEB_DIR / "index.html")

    return app
