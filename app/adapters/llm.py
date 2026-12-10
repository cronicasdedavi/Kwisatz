"""Provider-agnostic LLM adapter (OpenAI / OmniRoute compatible)."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Protocol
import httpx

from app.config import Settings, get_settings


@dataclass(frozen=True)
class LLMResponse:
    content: str
    model: str
    duration_ms: int
    cost_usd: float | None = None
    usage: dict | None = None


class ModelAdapterError(RuntimeError):
    """Raised when the configured LLM endpoint fails or is misconfigured."""


class ModelAdapter(Protocol):
    async def chat(self, messages: list[dict[str, str]], model: str | None = None) -> LLMResponse:
        ...


class OpenAICompatibleAdapter:
    """Adapter for OpenAI-compatible and OmniRoute `/chat/completions` endpoints."""

    def __init__(self, settings: Settings) -> None:
        self._base_url = settings.llm_base_url.rstrip("/")
        self._api_key = settings.llm_api_key
        self._default_model = settings.llm_model
        self._timeout = settings.llm_timeout_seconds

    async def chat(self, messages: list[dict[str, str]], model: str | None = None) -> LLMResponse:
        if not self._base_url:
            raise ModelAdapterError("LLM_BASE_URL não configurado.")
        if not self._api_key:
            raise ModelAdapterError("LLM_API_KEY não configurado no ambiente.")

        chosen_model = model or self._default_model
        url = f"{self._base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": chosen_model,
            "messages": messages,
        }

        started = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                resp = await client.post(url, json=payload, headers=headers)
        except httpx.HTTPError as exc:
            raise ModelAdapterError(f"Falha de rede ao chamar modelo: {exc}") from exc

        duration_ms = int((time.perf_counter() - started) * 1000)

        if resp.status_code >= 400:
            raise ModelAdapterError(
                f"Provedor retornou HTTP {resp.status_code}: {resp.text[:300]}"
            )

        data = resp.json()
        choices = data.get("choices") or []
        if not choices or not choices[0].get("message", {}).get("content"):
            raise ModelAdapterError("Resposta do modelo sem conteúdo válido.")

        usage = data.get("usage")
        cost_usd = None
        if isinstance(usage, dict) and isinstance(usage.get("cost"), (int, float)):
            cost_usd = float(usage["cost"])

        return LLMResponse(
            content=choices[0]["message"]["content"],
            model=data.get("model") or chosen_model,
            duration_ms=duration_ms,
            cost_usd=cost_usd,
            usage=usage if isinstance(usage, dict) else None,
        )


def get_model_adapter(settings: Settings | None = None) -> ModelAdapter:
    cfg = settings or get_settings()
    if cfg.llm_provider in ("openai", "openai_compatible", "omniroute"):
        return OpenAICompatibleAdapter(cfg)
    raise ModelAdapterError(f"LLM_PROVIDER desconhecido: {cfg.llm_provider}")
