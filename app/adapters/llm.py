"""Provider-agnostic LLM adapter and Model Router with safe fallback."""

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
    attempts: int = 1
    fallback_used: bool = False


class ModelAdapterError(RuntimeError):
    """Raised when the configured LLM endpoint fails or is misconfigured."""


class ModelAdapter(Protocol):
    async def chat(self, messages: list[dict[str, str]], model: str | None = None) -> LLMResponse:
        ...


class OpenAICompatibleAdapter:
    """Adapter for OpenAI-compatible and OmniRoute `/chat/completions` endpoints."""

    def __init__(self, base_url: str, api_key: str, default_model: str, timeout: float) -> None:
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._default_model = default_model
        self._timeout = timeout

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
            raise ModelAdapterError(f"Falha de rede ao chamar modelo '{chosen_model}': {exc}") from exc

        duration_ms = int((time.perf_counter() - started) * 1000)

        if resp.status_code >= 400:
            raise ModelAdapterError(
                f"Provedor ({chosen_model}) retornou HTTP {resp.status_code}: {resp.text[:300]}"
            )

        try:
            data = resp.json()
            content = data["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError):
            content = None
        if not content:
            raise ModelAdapterError(f"Resposta do modelo '{chosen_model}' sem conteúdo válido.")

        usage = data.get("usage")
        cost_usd = None
        if isinstance(usage, dict) and isinstance(usage.get("cost"), (int, float)):
            cost_usd = float(usage["cost"])

        return LLMResponse(
            content=content,
            model=data.get("model") or chosen_model,
            duration_ms=duration_ms,
            cost_usd=cost_usd,
            usage=usage if isinstance(usage, dict) else None,
        )


class ModelRouter:
    """Routes chat requests to primary adapter and falls back safely on errors."""

    def __init__(self, routes: list[tuple[ModelAdapter, str]]) -> None:
        self._routes = routes

    async def chat(self, messages: list[dict[str, str]], model: str | None = None) -> LLMResponse:
        errors: list[str] = []
        candidates = list(self._routes)
        if model:
            candidates = [(candidates[0][0], model), *candidates]

        for idx, (adapter, candidate_model) in enumerate(candidates, start=1):
            try:
                resp = await adapter.chat(messages, model=candidate_model)
                return LLMResponse(
                    content=resp.content,
                    model=resp.model,
                    duration_ms=resp.duration_ms,
                    cost_usd=resp.cost_usd,
                    usage=resp.usage,
                    attempts=idx,
                    fallback_used=idx > 1,
                )
            except ModelAdapterError as exc:
                errors.append(str(exc))

        raise ModelAdapterError(" | ".join(errors) or "Nenhum modelo disponível.")


def get_model_adapter(settings: Settings | None = None) -> ModelAdapter:
    cfg = settings or get_settings()
    if cfg.llm_provider not in ("openai", "openai_compatible", "omniroute"):
        raise ModelAdapterError(f"LLM_PROVIDER desconhecido: {cfg.llm_provider}")

    primary = OpenAICompatibleAdapter(
        base_url=cfg.llm_base_url,
        api_key=cfg.llm_api_key,
        default_model=cfg.llm_model,
        timeout=cfg.llm_timeout_seconds,
    )
    routes: list[tuple[ModelAdapter, str]] = [(primary, cfg.llm_model)]

    if cfg.llm_fallback_models:
        fb_adapter = OpenAICompatibleAdapter(
            base_url=cfg.llm_fallback_base_url or cfg.llm_base_url,
            api_key=cfg.llm_fallback_api_key or cfg.llm_api_key,
            default_model=cfg.llm_fallback_models[0],
            timeout=cfg.llm_timeout_seconds,
        )
        for fb_model in cfg.llm_fallback_models:
            routes.append((fb_adapter, fb_model))

    return ModelRouter(routes)
