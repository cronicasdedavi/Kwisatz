"""Shared pytest fixtures using an isolated SQLite database with Alembic migrations."""

from __future__ import annotations

import os
from pathlib import Path
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

import app.db as db_module
import app.main as main_module
import app.worker as worker_module


@pytest.fixture()
def isolated_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "test_kwisatz.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    if server := os.getenv("KWISATZ_TEST_DATABASE_URL"):  # PostgreSQL: banco vazio a cada teste
        admin = create_engine(server, isolation_level="AUTOCOMMIT")
        with admin.connect() as conn:
            conn.execute(text("DROP DATABASE IF EXISTS kwisatz_test WITH (FORCE)"))
            conn.execute(text("CREATE DATABASE kwisatz_test"))
        admin.dispose()
        db_url = server.rsplit("/", 1)[0] + "/kwisatz_test"

    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("KWISATZ_AUTH_TOKEN", "test-secret-token")
    monkeypatch.setenv("LLM_API_KEY", "test-llm-key")
    monkeypatch.setenv("LLM_BASE_URL", "https://example.invalid/v1")
    monkeypatch.setenv("LLM_MODEL", "test-model")

    alembic_cfg = Config("alembic.ini")
    command.upgrade(alembic_cfg, "head")

    engine = db_module.build_engine(db_url)
    testing_session_local = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

    monkeypatch.setattr(db_module, "engine", engine)
    monkeypatch.setattr(db_module, "SessionLocal", testing_session_local)
    monkeypatch.setattr(main_module, "SessionLocal", testing_session_local)
    monkeypatch.setattr(worker_module, "SessionLocal", testing_session_local)

    def _override_get_db():
        db = testing_session_local()
        try:
            yield db
        finally:
            db.close()

    main_module.app.dependency_overrides[db_module.get_db] = _override_get_db
    yield testing_session_local
    main_module.app.dependency_overrides.clear()
    engine.dispose()


@pytest.fixture()
def client(isolated_db):
    return TestClient(main_module.app)


@pytest.fixture()
def auth_headers() -> dict[str, str]:
    return {"Authorization": "Bearer test-secret-token"}


@pytest.fixture(autouse=True)
def reset_in_memory_state():
    """Bloqueio de tentativas e espera de modelos não podem vazar entre testes."""
    from app import auth
    from app.adapters import llm

    auth._failures.clear()
    llm._last_failure.clear()
