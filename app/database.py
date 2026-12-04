"""
Author: Jacob Wills-Brennan

Database engine, session handling, and schema setup.

File and server databases (SQLite file, PostgreSQL) are created and upgraded with Alembic
migrations, so schema changes never require deleting data. In-memory databases, used by the
tests, are created directly from the models because they only live for one test.
"""

import logging
from collections.abc import Iterator
from pathlib import Path

from fastapi import Request
from sqlalchemy import Engine, create_engine, event, inspect, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ALPHA_REVISION = "0001_alpha_schema"


class Base(DeclarativeBase):
    pass


def is_memory_database(database_url: str) -> bool:
    return database_url in ("sqlite://", "sqlite:///:memory:")


def _tune_sqlite(dbapi_connection, _record) -> None:
    """Write-ahead logging lets readers work while one request writes, and busy_timeout makes
    concurrent writers wait their turn instead of failing. Cuts tail latency under load."""
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.execute("PRAGMA busy_timeout=5000")
    cursor.close()


def make_engine(database_url: str) -> Engine:
    if database_url.startswith("sqlite"):
        options = {"connect_args": {"check_same_thread": False}}
        if is_memory_database(database_url):
            # Keep one shared connection so an in-memory database survives between requests.
            options["poolclass"] = StaticPool
            return create_engine(database_url, **options)
        engine = create_engine(database_url, **options)
        event.listen(engine, "connect", _tune_sqlite)
        return engine
    return create_engine(database_url, pool_pre_ping=True, pool_size=10, max_overflow=20)


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def init_db(engine: Engine) -> None:
    """Create every table straight from the models (used for in-memory test databases)."""
    from app import models  # noqa: F401  (registers the tables on Base)

    Base.metadata.create_all(engine)


def alembic_config(connection=None):
    from alembic.config import Config

    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "migrations"))
    if connection is not None:
        config.attributes["connection"] = connection
    return config


def run_migrations(engine: Engine) -> None:
    """Upgrade the database to the latest migration.

    A database created by the Alpha release has tables but no migration history. It is
    stamped as the Alpha schema first, then upgraded, so existing data is kept.
    """
    from alembic import command

    with engine.begin() as connection:
        tables = set(inspect(connection).get_table_names())
        config = alembic_config(connection)
        if "users" in tables and "alembic_version" not in tables:
            logger.info("Found an Alpha database without migration history; stamping it.")
            command.stamp(config, ALPHA_REVISION)
        command.upgrade(config, "head")


def setup_database(engine: Engine, database_url: str, auto_migrate: bool) -> None:
    if is_memory_database(database_url):
        init_db(engine)
    elif auto_migrate:
        run_migrations(engine)


def check_database(engine: Engine) -> bool:
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return True
    except Exception:
        logger.exception("Database health check failed.")
        return False


def get_db(request: Request) -> Iterator[Session]:
    session = request.app.state.session_factory()
    try:
        yield session
    finally:
        session.close()
