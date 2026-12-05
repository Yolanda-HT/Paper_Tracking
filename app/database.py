from __future__ import annotations

from collections.abc import Generator
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_settings


class Base(DeclarativeBase):
    pass


def _build_engine(database_url: str | None = None):
    url = database_url or get_settings().effective_database_url
    connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
    return create_engine(
        url,
        connect_args=connect_args,
        pool_pre_ping=not url.startswith("sqlite"),
        future=True,
    )


engine = _build_engine()
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine, future=True)


def init_db(target_engine=None) -> None:
    from app import models  # noqa: F401

    eng = target_engine or engine
    Base.metadata.create_all(bind=eng)
    # Lightweight additive migrations for existing DBs
    insp = inspect(eng)
    if insp.has_table("comments"):
        cols = {c["name"] for c in insp.get_columns("comments")}
        if "parent_id" not in cols:
            with eng.begin() as conn:
                conn.execute(text("ALTER TABLE comments ADD COLUMN parent_id VARCHAR(36)"))
        if "quote" not in cols:
            with eng.begin() as conn:
                conn.execute(text("ALTER TABLE comments ADD COLUMN quote TEXT"))
    if insp.has_table("papers"):
        pcols = {c["name"] for c in insp.get_columns("papers")}
        if "deep_dives_json" not in pcols:
            with eng.begin() as conn:
                conn.execute(text("ALTER TABLE papers ADD COLUMN deep_dives_json JSON"))
        if "has_pdf" not in pcols:
            with eng.begin() as conn:
                conn.execute(text("ALTER TABLE papers ADD COLUMN has_pdf BOOLEAN NOT NULL DEFAULT FALSE"))


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
