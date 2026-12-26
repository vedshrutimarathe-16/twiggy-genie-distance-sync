"""Shared pytest fixtures with temporary SQLite DB, seeded dataset, and fixed IST clock."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.clock import Clock
from app.config import BASE_DIR, Settings
from app.dataset import seed_database
from app.db import Database
from app.main import create_app


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    return Settings(
        app_env="test",
        database_path=tmp_path / "test_twiggy.db",
        dataset_dir=BASE_DIR / "data" / "dataset",
        allowed_origins=("http://127.0.0.1:8000", "http://localhost:8000"),
        llm_provider="fake",
        openrouter_api_key="",
        fixed_now_iso="2026-12-26T13:30:00+05:30",  # 1:30 PM IST (inside 10:00-23:00)
    )


@pytest.fixture()
def fixed_clock() -> Clock:
    return Clock.fixed("2026-12-26T13:30:00+05:30")


@pytest.fixture()
def app(settings: Settings, fixed_clock: Clock):
    db = Database(settings.database_path)
    seed_database(db, settings)
    return create_app(settings=settings, clock=fixed_clock, auto_seed=True)


@pytest.fixture()
def client(app):
    with TestClient(app) as c:
        yield c
