"""SQLite WAL-mode SQLAlchemy engine and session factory."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

from sqlalchemy import Engine, create_engine, event, text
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
        self._apply_additive_migrations()

    def _apply_additive_migrations(self) -> None:
        if self.engine.dialect.name != "sqlite":
            return
        with self.engine.begin() as conn:
            table_info = conn.execute(text("PRAGMA table_info(post_jobs)")).fetchall()
            existing_cols = {row[1] for row in table_info}
            additive_columns = (
                ("handoff_prepared_at", "DATETIME"),
                ("recommended_web_scheduled_at", "DATETIME"),
                ("web_scheduled_at", "DATETIME"),
                ("handoff_notes", "TEXT NOT NULL DEFAULT ''"),
            )
            for col_name, ddl_type in additive_columns:
                if col_name not in existing_cols:
                    conn.execute(text(f"ALTER TABLE post_jobs ADD COLUMN {col_name} {ddl_type}"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_post_jobs_publish_mode ON post_jobs (publish_mode)"))

    def get_session(self) -> Generator[Session, None, None]:
        session = self.session_factory()
        try:
            yield session
        finally:
            session.close()
