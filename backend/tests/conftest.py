from pathlib import Path
from typing import Any, Callable

import pytest
from sqlalchemy import Engine

from app.core.config import Settings
from app.db.session import create_sqlite_engine, init_db
from app.main import create_app


@pytest.fixture
def db_url(tmp_path: Path) -> str:
    return f"sqlite:///{tmp_path / 'smartmeet_test.db'}"


@pytest.fixture
def db_engine(db_url: str):
    engine = create_sqlite_engine(db_url)
    init_db(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def make_settings(db_url: str) -> Callable[..., Settings]:
    def _factory(**overrides: Any) -> Settings:
        defaults: dict[str, Any] = {
            "app_env": "test",
            "provider_mode": "offline_demo",
            "demo_mode": True,
            "api_key": "",
            "database_url": db_url,
            "max_upload_bytes": 1024 * 1024,
            "max_transcript_chars": 12000,
            "max_concurrent_jobs": 2,
            "processing_timeout_seconds": 10.0,
        }
        defaults.update(overrides)
        return Settings(**defaults)

    return _factory


@pytest.fixture
def make_app(db_engine: Engine, make_settings: Callable[..., Settings]):
    def _factory(**kwargs: Any):
        settings_overrides = kwargs.pop("settings", {})
        cfg = make_settings(**settings_overrides)
        return create_app(cfg, engine=db_engine, **kwargs)

    return _factory
