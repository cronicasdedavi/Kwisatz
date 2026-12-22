"""Provider-agnostic LLM adapter and Model Router with safe fallback."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import os
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, replace
from datetime import date
from typing import Protocol
from urllib.parse import urlsplit
import httpx
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app import db
from app.config import Settings, get_settings
from app.models import PaidCall


@dataclass(frozen=True)
class LLMResponse:
    content: str
    model: str
    duration_ms: int
    cost_usd: float | None = None
    usage: dict | None = None
    attempts: int = 1
    fallback_used: bool = False
    failed_models: tuple[str, ...] = ()


class ModelAdapterError(RuntimeError):
    """Raised when the configured LLM endpoint fails or is misconfigured."""

    failed_models: tuple[str, ...] = ()


# falha recente manda a rota para o fim da fila durante este período
COOLDOWN_SECONDS = 120
_last_failure: dict[tuple[str, str], float] = {}


def is_cooling(base_url: str, model: str) -> bool:
    return time.monotonic() - _last_failure.get((base_url, model), -COOLDOWN_SECONDS) < COOLDOWN_SECONDS


_PAID_HOSTS = ("api.openai.com", "api.anthropic.com")


def _count_paid_call(url: str) -> None:
    """Teto diário nos provedores pagos, para um laço ou tarefa em excesso não virar conta."""
    host = urlsplit(url).hostname
    if host not in _PAID_HOSTS:
        return
    limit = int(os.getenv("KWISATZ_PAID_DAILY_LIMIT") or 100)
    today = date.today().isoformat()
    # shortcut: conta chamadas, não dinheiro; somar tokens se o uso pago virar rotina
    bump = (update(PaidCall).where(PaidCall.day == today, PaidCall.calls < limit)
            .values(calls=PaidCall.calls + 1))
    try:
        with db.SessionLocal() as session:
            if not session.get(PaidCall, today):
                try:
                    session.add(PaidCall(day=today, calls=0))
                    session.commit()
                except IntegrityError:  # o outro processo criou o dia primeiro
                    session.rollback()
            counted = session.execute(bump).rowcount
            session.commit()
    except SQLAlchemyError as exc:  # sem conseguir contar, não gasta
        raise ModelAdapterError(f"Contador de chamadas pagas indisponível ({type(exc).__name__}).") from exc
    if not counted:
        raise ModelAdapterError(f"Limite diário de {limit} chamadas pagas atingido (KWISATZ_PAID_DAILY_LIMIT).")


def _is_local_host(host: str) -> bool:
    """localhost, IP privado ou nome sem domínio (ex.: serviço do Docker)."""
    try:
        return ipaddress.ip_address(host).is_private
    except ValueError:
        return "." not in host or host.endswith(".local")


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

    def _request(self, messages, model: str | None) -> tuple[str, str, dict, dict]:
        """Valida a configuração e devolve (modelo, url, cabeçalhos, corpo)."""
        if not self._base_url:
            raise ModelAdapterError("LLM_BASE_URL não configurado.")
        if not self._api_key:
            raise ModelAdapterError("LLM_API_KEY não configurado no ambiente.")

        parts = urlsplit(self._base_url)
        if parts.scheme != "https" and not _is_local_host(parts.hostname or ""):
            raise ModelAdapterError("Endpoint remoto sem HTTPS recusado: a chave viajaria em texto puro.")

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
        return chosen_model, url, headers, payload

    def _http_error(self, model: str, status: int, text: str) -> ModelAdapterError:
        return ModelAdapterError(
            f"Provedor ({model}) retornou HTTP {status}: {text.replace(self._api_key, '***')[:300]}")

    async def stream(self, messages: list[dict[str, str]], model: str | None = None) -> AsyncIterator[str]:
        """Devolve o texto aos pedaços, assim que o modelo escreve (SSE do formato OpenAI)."""
        chosen_model, url, headers, payload = self._request(messages, model)
        await asyncio.to_thread(_count_paid_call, url)
        got = False
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                async with client.stream("POST", url, json={**payload, "stream": True}, headers=headers) as resp:
                    if resp.status_code >= 400:
                        text = (await resp.aread()).decode("utf-8", "replace")
                        raise self._http_error(chosen_model, resp.status_code, text)
                    async for line in resp.aiter_lines():
                        data = line.removeprefix("data:").strip()
                        if not line.startswith("data:") or data == "[DONE]":
                            continue
                        try:
                            piece = json.loads(data)["choices"][0]["delta"].get("content")
                        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
                            continue  # linha de controle ou de uso, sem texto
                        if piece:
                            got = True
                            yield piece
        except httpx.HTTPError as exc:
            raise ModelAdapterError(f"Falha de rede ao chamar modelo '{chosen_model}': {exc}") from exc
        if not got:
            raise ModelAdapterError(f"Resposta do modelo '{chosen_model}' sem conteúdo válido.")

    async def chat(self, messages: list[dict[str, str]], model: str | None = None) -> LLMResponse:
        chosen_model, url, headers, payload = self._request(messages, model)
        await asyncio.to_thread(_count_paid_call, url)
        started = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                resp = await client.post(url, json=payload, headers=headers)
        except httpx.HTTPError as exc:
            raise ModelAdapterError(f"Falha de rede ao chamar modelo '{chosen_model}': {exc}") from exc

        duration_ms = int((time.perf_counter() - started) * 1000)

        if resp.status_code >= 400:
            raise self._http_error(chosen_model, resp.status_code, resp.text)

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


async def embed(base_url: str, api_key: str, model: str, texts: list[str]) -> list[list[float]]:
    """Vetores pela API compatível com OpenAI (`/embeddings`), ex.: Ollama."""
    parts = urlsplit(base_url)
    if parts.scheme != "https" and not _is_local_host(parts.hostname or ""):
        raise ModelAdapterError("Endpoint remoto sem HTTPS recusado.")
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(f"{base_url.rstrip('/')}/embeddings", json={"model": model, "input": texts},
                                     headers={"Authorization": f"Bearer {api_key}"})
        resp.raise_for_status()
        vectors = [item["embedding"] for item in resp.json()["data"]]
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        raise ModelAdapterError(f"Falha ao gerar embeddings: {type(exc).__name__}") from exc
    if len(vectors) != len(texts):
        raise ModelAdapterError("Resposta de embeddings incompleta.")
    return vectors


class ModelRouter:
    """Routes chat requests to primary adapter and falls back safely on errors."""

    def __init__(self, routes: list[tuple[ModelAdapter, str]]) -> None:
        self._routes = routes

    def _ordered(self, model: str | None) -> list[tuple[ModelAdapter, str]]:
        candidates = list(self._routes)
        if model:
            candidates = [(candidates[0][0], model), *candidates]
        # ordenação estável: rotas que falharam há pouco vão para o fim
        candidates.sort(key=lambda r: is_cooling(getattr(r[0], "_base_url", str(id(r[0]))), r[1]))
        return candidates

    async def stream(self, messages: list[dict[str, str]], info: dict, model: str | None = None) -> AsyncIterator[str]:
        """Como chat(), aos pedaços. Só troca de rota antes do primeiro pedaço chegar.

        Preenche info com model, attempts e failed_models.
        """
        errors: list[str] = []
        failed: list[str] = []
        for idx, (adapter, candidate_model) in enumerate(self._ordered(model), start=1):
            key = (getattr(adapter, "_base_url", str(id(adapter))), candidate_model)
            info.update(model=candidate_model, attempts=idx, failed_models=tuple(failed))
            started = False
            try:
                async for piece in adapter.stream(messages, model=candidate_model):
                    started = True
                    yield piece
            except ModelAdapterError as exc:
                _last_failure[key] = time.monotonic()
                errors.append(str(exc))
                failed.append(candidate_model)
                if started:  # trocar de modelo agora misturaria duas respostas
                    info["failed_models"] = tuple(failed)
                    raise
                continue
            _last_failure.pop(key, None)
            return
        error = ModelAdapterError(" | ".join(errors) or "Nenhum modelo disponível.")
        error.failed_models = tuple(failed)
        info["failed_models"] = ()  # quem registra é o erro
        raise error

    async def chat(self, messages: list[dict[str, str]], model: str | None = None) -> LLMResponse:
        errors: list[str] = []
        failed: list[str] = []
        candidates = self._ordered(model)

        for idx, (adapter, candidate_model) in enumerate(candidates, start=1):
            key = (getattr(adapter, "_base_url", str(id(adapter))), candidate_model)
            try:
                resp = await adapter.chat(messages, model=candidate_model)
            except ModelAdapterError as exc:
                _last_failure[key] = time.monotonic()
                errors.append(str(exc))
                failed.append(candidate_model)
                continue
            _last_failure.pop(key, None)
            return replace(resp, attempts=idx, fallback_used=idx > 1, failed_models=tuple(failed))

        error = ModelAdapterError(" | ".join(errors) or "Nenhum modelo disponível.")
        error.failed_models = tuple(failed)
        raise error


# 0 = local, 1 = nuvem com plano gratuito (ou gateway), 2 = pago
_TIERS = {"ollama": 0, "omniroute": 1, "gemini": 1, "openai": 2, "claude": 2}


def get_model_adapter(settings: Settings | None = None, complex_task: bool = False) -> ModelAdapter:
    """Monta a ordem de rotas. Tarefas complexas tentam antes a nuvem gratuita; pagos por último."""
    cfg = settings or get_settings()
    if cfg.llm_provider not in ("openai", "openai_compatible", "omniroute"):
        raise ModelAdapterError(f"LLM_PROVIDER desconhecido: {cfg.llm_provider}")

    def adapter(base_url: str, key: str, model: str) -> OpenAICompatibleAdapter:
        return OpenAICompatibleAdapter(base_url, key, model, cfg.llm_timeout_seconds)

    primary = adapter(cfg.llm_base_url, cfg.llm_api_key, cfg.llm_model)
    routes: list[tuple[ModelAdapter, str]] = [(primary, cfg.llm_model)]
    for fb_model in cfg.llm_fallback_models:
        fb = adapter(cfg.llm_fallback_base_url or cfg.llm_base_url,
                     cfg.llm_fallback_api_key or cfg.llm_api_key, fb_model)
        routes.append((fb, fb_model))

    extras = sorted(cfg.extra_providers, key=lambda p: _TIERS[p[0]])
    free_cloud = [(adapter(u, k, m), m) for n, u, k, m in extras if complex_task and _TIERS[n] == 1]
    rest = [(adapter(u, k, m), m) for n, u, k, m in extras if not (complex_task and _TIERS[n] == 1)]
    ordered = free_cloud + routes + rest
    if not cfg.llm_api_key and extras:  # rota principal sem chave só falharia e sujaria as métricas
        ordered = [r for r in ordered if r[0] is not primary]
    return ModelRouter(ordered)
