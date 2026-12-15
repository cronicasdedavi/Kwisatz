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
    extra_providers: tuple[tuple[str, str, str, str], ...] = ()  # (nome, url, chave, modelo)
    evolve_hours: float = 0.0
    embed_model: str = ""  # vazio = memória só por palavras
    embed_base_url: str = ""
    embed_api_key: str = ""


def _extra_providers() -> tuple[tuple[str, str, str, str], ...]:
    """Provedores adicionais, todos pela API compatível com OpenAI."""
    env = os.getenv
    found = []
    if env("OLLAMA_MODEL"):
        found.append(("ollama", env("OLLAMA_BASE_URL", "http://localhost:11434/v1"), "ollama", env("OLLAMA_MODEL")))
    if env("OMNIROUTE_API_KEY"):
        found.append(("omniroute", env("OMNIROUTE_BASE_URL", "http://localhost:20128/v1"),
                      env("OMNIROUTE_API_KEY"), env("OMNIROUTE_MODEL", "auto")))
    if env("GEMINI_API_KEY"):
        found.append(("gemini", "https://generativelanguage.googleapis.com/v1beta/openai",
                      env("GEMINI_API_KEY"), env("GEMINI_MODEL", "gemini-3.8-flash")))
    # pagos: só com opt-in explícito, mesmo que a chave já exista no sistema
    if env("KWISATZ_ALLOW_PAID") == "1":
        if env("OPENAI_API_KEY"):
            found.append(("openai", "https://api.openai.com/v1", env("OPENAI_API_KEY"),
                          env("OPENAI_MODEL", "gpt-6-luna")))
        if env("ANTHROPIC_API_KEY"):
            found.append(("claude", "https://api.anthropic.com/v1", env("ANTHROPIC_API_KEY"),
                          env("ANTHROPIC_MODEL", "claude-haiku-5-5")))
    return tuple(found)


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
        extra_providers=_extra_providers(),
        evolve_hours=float(os.getenv("KWISATZ_EVOLVE_HOURS") or 0),
        embed_model=os.getenv("KWISATZ_EMBED_MODEL", ""),
        embed_base_url=os.getenv("KWISATZ_EMBED_URL") or "http://localhost:11434/v1",
        embed_api_key=os.getenv("KWISATZ_EMBED_API_KEY") or "ollama",
    )
