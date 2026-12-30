from typing import Any

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.pool import StaticPool

from app.db.models import Base


def is_in_memory(database_url: str) -> bool:
    return database_url.rstrip("/") in {"sqlite://", "sqlite:///:memory:"}


def create_sqlite_engine(database_url: str) -> Engine:
    if not database_url.startswith("sqlite"):
        raise ValueError("Only SQLite DATABASE_URL values are supported.")
    in_mem = is_in_memory(database_url)
    kwargs: dict[str, Any] = {
        "echo": False,
        "connect_args": {"check_same_thread": False, "timeout": 10.0},
    }
    if in_mem:
        kwargs["poolclass"] = StaticPool
    engine = create_engine(database_url, **kwargs)

    @event.listens_for(engine, "connect")
    def _configure_sqlite(dbapi_conn: Any, _record: Any) -> None:
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys = ON")
        cur.execute("PRAGMA busy_timeout = 5000")
        if not in_mem:
            cur.execute("PRAGMA journal_mode = WAL")
        cur.close()

    return engine


def init_db(engine: Engine) -> None:
    Base.metadata.create_all(engine)
