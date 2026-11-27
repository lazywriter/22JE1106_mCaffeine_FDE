"""Database engine and session handling (SQLAlchemy 2)."""
from __future__ import annotations

import logging
from collections.abc import Iterator

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_settings

log = logging.getLogger(__name__)


class Base(DeclarativeBase):
    pass


_engine: Engine | None = None
_SessionLocal: sessionmaker | None = None


def get_engine() -> Engine:
    global _engine, _SessionLocal
    if _engine is None:
        settings = get_settings()
        if settings.is_sqlite:
            engine = create_engine(settings.database_url, connect_args={"check_same_thread": False})

            @event.listens_for(engine, "connect")
            def _sqlite_fk(dbapi_conn, _):  # enforce foreign keys in SQLite too
                dbapi_conn.execute("PRAGMA foreign_keys=ON")
        else:
            engine = create_engine(
                settings.database_url,
                pool_pre_ping=True,       # drop dead connections after the DB idles/suspends (Neon, Supabase)
                pool_size=5,
                max_overflow=5,
                pool_recycle=300,
                # connect_timeout: /health fails fast instead of hanging when the DB is down.
                # prepare_threshold=None: safe behind PgBouncer/Supavisor poolers.
                connect_args={"connect_timeout": 5, "prepare_threshold": None},
            )
        _engine = engine
        _SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    return _engine


def get_db() -> Iterator[Session]:
    """FastAPI dependency: one session per request, always closed."""
    get_engine()
    assert _SessionLocal is not None
    db = _SessionLocal()
    try:
        yield db
    finally:
        db.close()


def session_scope() -> Session:
    get_engine()
    assert _SessionLocal is not None
    return _SessionLocal()


def ping_database() -> None:
    """Raises if the database cannot answer a trivial query."""
    with get_engine().connect() as conn:
        conn.execute(text("SELECT 1"))


APPEND_ONLY_TRIGGER_SQL = [
    """
    CREATE OR REPLACE FUNCTION po_action_log_append_only() RETURNS trigger AS $$
    BEGIN
        RAISE EXCEPTION 'po_action_log is append-only: % is not allowed', TG_OP;
    END;
    $$ LANGUAGE plpgsql;
    """,
    "DROP TRIGGER IF EXISTS po_action_log_no_update_delete ON po_action_log;",
    """
    CREATE TRIGGER po_action_log_no_update_delete
    BEFORE UPDATE OR DELETE ON po_action_log
    FOR EACH ROW EXECUTE FUNCTION po_action_log_append_only();
    """,
]


def init_db() -> None:
    """Create tables if missing and, on Postgres, make the action history append-only in the DB itself."""
    from app import models  # noqa: F401  (registers tables)

    engine = get_engine()
    Base.metadata.create_all(engine)
    if engine.dialect.name == "postgresql":
        with engine.begin() as conn:
            for stmt in APPEND_ONLY_TRIGGER_SQL:
                conn.execute(text(stmt))
    log.info("database ready (dialect=%s)", engine.dialect.name)
