"""SQLite WAL-mode SQLAlchemy engine and session factory."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


class Base(DeclarativeBase):
    """Base declarative class for all ORM models."""


def _configure_sqlite_pragma(dbapi_connection, _connection_record) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL;")
    cursor.execute("PRAGMA foreign_keys=ON;")
    cursor.execute("PRAGMA busy_timeout=5000;")
    cursor.execute("PRAGMA synchronous=NORMAL;")
    cursor.close()


def create_sqlite_engine(db_path: Path | str) -> Engine:
    if str(db_path) == ":memory:":
        url = "sqlite:///:memory:"
    else:
        resolved_path = Path(db_path)
        resolved_path.parent.mkdir(parents=True, exist_ok=True)
        url = f"sqlite:///{resolved_path.as_posix()}"
    engine = create_engine(
        url,
        connect_args={"check_same_thread": False},
        future=True,
    )
    event.listen(engine, "connect", _configure_sqlite_pragma)
    return engine


class DatabaseManager:
    """Manages SQLAlchemy engine and session creation."""

    def __init__(self, db_path: Path | str) -> None:
        self.engine = create_sqlite_engine(db_path)
        self.session_factory = sessionmaker(
            bind=self.engine,
            autoflush=False,
            autocommit=False,
            expire_on_commit=False,
            class_=Session,
        )

    def create_all(self) -> None:
        # Import models so metadata is registered before create_all
        from app.db import models  # noqa: F401

        Base.metadata.create_all(bind=self.engine)

    def get_session(self) -> Generator[Session, None, None]:
        session = self.session_factory()
        try:
            yield session
        finally:
            session.close()
