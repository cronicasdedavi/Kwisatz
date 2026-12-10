"""Application configuration loaded exclusively from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Settings:
    auth_token: str
    database_url: str
    llm_provider: str
    llm_base_url: str
    llm_api_key: str
    llm_model: str
    llm_fallback_models: tuple[str, ...]
    llm_fallback_base_url: str
    llm_fallback_api_key: str
    llm_timeout_seconds: float
    worker_poll_interval: float


def _parse_csv(raw: str) -> tuple[str, ...]:
    return tuple(item.strip() for item in raw.split(",") if item.strip())


def get_settings() -> Settings:
    return Settings(
        auth_token=os.getenv("KWISATZ_AUTH_TOKEN", ""),
        database_url=os.getenv(
            "DATABASE_URL",
            "postgresql+psycopg://kwisatz:kwisatz@localhost:5432/kwisatz",
        ),
        llm_provider=os.getenv("LLM_PROVIDER", "openai_compatible"),
        llm_base_url=os.getenv("LLM_BASE_URL", "https://api.openai.com/v1").rstrip("/"),
        llm_api_key=os.getenv("LLM_API_KEY", ""),
        llm_model=os.getenv("LLM_MODEL", "gpt-4o-mini"),
        llm_fallback_models=_parse_csv(os.getenv("LLM_FALLBACK_MODELS", "")),
        llm_fallback_base_url=os.getenv("LLM_FALLBACK_BASE_URL", "").rstrip("/"),
        llm_fallback_api_key=os.getenv("LLM_FALLBACK_API_KEY", ""),
        llm_timeout_seconds=float(os.getenv("LLM_TIMEOUT_SECONDS", "45")),
        worker_poll_interval=float(os.getenv("WORKER_POLL_INTERVAL", "1.5")),
    )
