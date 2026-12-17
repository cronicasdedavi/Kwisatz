"""Tests for persistent memory retrieval, /lembrar chat command, ModelRouter fallback, and export."""

from __future__ import annotations

import asyncio
import pytest

from app.adapters.llm import LLMResponse, ModelAdapterError, ModelRouter
import app.main as main_module


def test_memory_crud_and_chat_injection(client, auth_headers, monkeypatch: pytest.MonkeyPatch):
    captured_prompts: list[list[dict[str, str]]] = []

    class CapturingAdapter:
        async def chat(self, messages, model=None):
            captured_prompts.append(messages)
            return LLMResponse(
                content="Entendido, considerando sua preferência.",
                model=model or "fake-model",
                duration_ms=10,
                attempts=1,
                fallback_used=False,
            )

    monkeypatch.setattr(main_module, "get_model_adapter", lambda: CapturingAdapter())

    conv = client.post("/api/v1/conversations", json={"title": "Memória"}, headers=auth_headers).json()

    # Save via /lembrar shortcut
    rem = client.post(
        f"/api/v1/conversations/{conv['id']}/messages",
        json={"content": "/lembrar Eu prefiro respostas diretas em português."},
        headers=auth_headers,
    )
    assert rem.status_code == 200
    assert "Memória salva" in rem.json()["assistant_message"]["content"]

    # Create via API
    created = client.post(
        "/api/v1/memories",
        json={"kind": "operational", "content": "Meu servidor alvo é o Render gratuito.", "importance": 0.9},
        headers=auth_headers,
    )
    assert created.status_code == 201
    mem_id = created.json()["id"]

    # Query memories
    listed = client.get("/api/v1/memories?q=português", headers=auth_headers).json()
    assert any("português" in m["content"] for m in listed)

    # Chat message retrieves relevant memory into system prompt
    chat_resp = client.post(
        f"/api/v1/conversations/{conv['id']}/messages",
        json={"content": "Qual idioma prefiro nas respostas?"},
        headers=auth_headers,
    )
    assert chat_resp.status_code == 200
    assert captured_prompts
    system_msg = captured_prompts[0][-1]["content"]  # memória vai junto da pergunta, no fim
    assert "respostas diretas em português" in system_msg

    # Export endpoint includes memories
    exported = client.get("/api/v1/export", headers=auth_headers).json()
    assert len(exported["memories"]) >= 2

    # Delete memory
    assert client.delete(f"/api/v1/memories/{mem_id}", headers=auth_headers).status_code == 204


def test_model_router_fallback_on_primary_failure():
    class FailingAdapter:
        async def chat(self, messages, model=None):
            raise ModelAdapterError("primary timeout")

    class BackupAdapter:
        async def chat(self, messages, model=None):
            return LLMResponse(content="ok do fallback", model=model or "backup", duration_ms=5)

    router = ModelRouter([(FailingAdapter(), "primary-model"), (BackupAdapter(), "fallback-model")])
    resp = asyncio.run(router.chat([{"role": "user", "content": "oi"}]))
    assert resp.content == "ok do fallback"
    assert resp.model == "fallback-model"
    assert resp.attempts == 2
    assert resp.fallback_used is True
