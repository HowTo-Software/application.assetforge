"""Database engine, session handling and shared column types."""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import JSON, DateTime, create_engine, event
from sqlalchemy.dialects.mssql import DATETIME2
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.types import TypeDecorator

from . import mssql


def utcnow() -> datetime:
    return datetime.now(UTC)


class UTCDateTime(TypeDecorator):
    """Timezone-aware UTC datetimes on every backend (stored without an offset in SQL Server and SQLite)."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def load_dialect_impl(self, dialect):  # noqa: ANN001
        return dialect.type_descriptor(DATETIME2(6) if dialect.name == "mssql" else self.impl)

    def process_bind_param(self, value: datetime | None, dialect):  # noqa: ANN001
        if value is None:
            return None
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        value = value.astimezone(UTC)
        return value.replace(tzinfo=None) if dialect.name == "mssql" else value

    def process_result_value(self, value: datetime | None, dialect):  # noqa: ANN001
        if value is None:
            return None
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


JSONType = JSON


class Base(DeclarativeBase):
    pass


def _json(value) -> str:  # noqa: ANN001
    return json.dumps(value, ensure_ascii=False)  # searched as text: accents must stay readable


def chunked(values: Iterable[str], size: int = 1000) -> Iterator[list[str]]:
    """Distinct values in lists short enough for one ``IN``: SQL Server takes at most 2100 parameters per statement."""
    distinct = list(dict.fromkeys(values))
    for start in range(0, len(distinct), size):
        yield distinct[start:start + size]


class Database:
    def __init__(self, url: str, pool_size: int = 20, max_overflow: int = 20, pool_timeout: int = 30) -> None:
        connect_args: dict = {}
        pool: dict = {}
        if url.startswith("sqlite"):
            connect_args = {"check_same_thread": False, "timeout": 30}
            path = url.split("///", 1)[-1]
            if path and path != ":memory:":
                Path(path).parent.mkdir(parents=True, exist_ok=True)
        elif url.startswith("mssql+pyodbc://"):
            pool = {"pool_size": pool_size, "max_overflow": max_overflow, "pool_timeout": pool_timeout, "pool_recycle": 1800}
        else:
            raise ValueError("ASSETFORGE_DATABASE_URL must start with mssql+pyodbc:// (or sqlite:// for development and tests)")
        self.engine: Engine = create_engine(url, connect_args=connect_args, pool_pre_ping=True, future=True, json_serializer=_json, **pool)
        if self.engine.dialect.name == "mssql":
            mssql.configure(self.engine)
        if url.startswith("sqlite"):
            @event.listens_for(self.engine, "connect")
            def _pragmas(dbapi_conn, _):  # noqa: ANN001
                cur = dbapi_conn.cursor()
                cur.execute("PRAGMA journal_mode=WAL")
                cur.execute("PRAGMA busy_timeout=30000")
                cur.execute("PRAGMA foreign_keys=ON")
                cur.close()
        self.dialect = self.engine.dialect.name
        self.session_factory = sessionmaker(self.engine, expire_on_commit=False, autoflush=False)

    def create_all(self) -> None:
        from . import models  # noqa: F401  (register tables)

        with self.engine.begin() as conn:
            if self.dialect == "mssql":
                mssql.check_database(conn)
            Base.metadata.create_all(conn)

    def session(self) -> Session:
        return self.session_factory()

    def dispose(self) -> None:
        self.engine.dispose()


def session_scope(db: Database) -> Iterator[Session]:
    s = db.session()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()
