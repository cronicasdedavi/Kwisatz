"""End-to-end tests for auth, chat, model adapter, tasks (pause/resume/cancel), and worker."""

from __future__ import annotations

import asyncio
import pytest

from app.adapters.llm import LLMResponse
import app.main as main_module
import app.worker as worker_module


class FakeAdapter:
    async def chat(self, messages, model=None):
        last_user = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
        return LLMResponse(
            content=f"Resposta simulada para: {last_user}",
            model=model or "fake-model",
            duration_ms=12,
            cost_usd=0.0001,
            usage={"total_tokens": 25},
        )


def test_auth_required_and_health_public(client):
    assert client.get("/health").status_code == 200
    assert client.get("/api/v1/conversations").status_code == 401
    assert client.get("/api/v1/tasks").status_code == 401
    assert client.get("/api/v1/logs").status_code == 401


def test_chat_flow_and_logs(client, auth_headers, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(main_module, "get_model_adapter", lambda: FakeAdapter())

    conv_resp = client.post("/api/v1/conversations", json={"title": "Teste Chat"}, headers=auth_headers)
    assert conv_resp.status_code == 201
    conv_id = conv_resp.json()["id"]

    msg_resp = client.post(
        f"/api/v1/conversations/{conv_id}/messages",
        json={"content": "Olá KWISATZ"},
        headers=auth_headers,
    )
    assert msg_resp.status_code == 200
    body = msg_resp.json()
    assert body["user_message"]["content"] == "Olá KWISATZ"
    assert body["assistant_message"]["content"] == "Resposta simulada para: Olá KWISATZ"

    history = client.get(f"/api/v1/conversations/{conv_id}/messages", headers=auth_headers)
    assert history.status_code == 200
    assert len(history.json()) == 2

    logs = client.get("/api/v1/logs", headers=auth_headers)
    assert logs.status_code == 200
    assert any(l["action"] == "chat_completion" and l["verified"] is True for l in logs.json())


def test_task_lifecycle_pause_resume_cancel_and_worker(
    client,
    auth_headers,
    isolated_db,
    monkeypatch: pytest.MonkeyPatch,
):
    async def fake_wiki(topic: str) -> dict:
        return {
            "source_url": "https://pt.wikipedia.org/wiki/Fotoss%C3%ADntese",
            "title": topic,
            "extract": "Fotossíntese é o processo físico-químico realizado por plantas.",
            "lang": "pt",
            "fetched_at": "2026-12-10T18:00:00+00:00",
        }

    monkeypatch.setattr(worker_module, "fetch_wikipedia_summary", fake_wiki)
    monkeypatch.setattr(worker_module, "get_model_adapter", lambda _settings=None: FakeAdapter())

    # Idempotency check
    t1 = client.post(
        "/api/v1/tasks",
        json={"type": "research_topic", "title": "Pesquisar Fotossíntese", "payload": {"topic": "Fotossíntese"}, "idempotency_key": "k-1"},
        headers=auth_headers,
    )
    assert t1.status_code == 201
    t1_dup = client.post(
        "/api/v1/tasks",
        json={"type": "research_topic", "title": "Pesquisar Fotossíntese", "payload": {"topic": "Fotossíntese"}, "idempotency_key": "k-1"},
        headers=auth_headers,
    )
    assert t1_dup.json()["id"] == t1.json()["id"]

    task_id = t1.json()["id"]

    # Pause -> Worker skips paused task -> Resume -> Worker completes
    assert client.post(f"/api/v1/tasks/{task_id}/pause", headers=auth_headers).json()["status"] == "paused"
    with isolated_db() as db:
        assert asyncio.run(worker_module.run_once(db)) is False

    assert client.post(f"/api/v1/tasks/{task_id}/resume", headers=auth_headers).json()["status"] == "queued"
    with isolated_db() as db:
        assert asyncio.run(worker_module.run_once(db)) is True

    done = client.get(f"/api/v1/tasks/{task_id}", headers=auth_headers).json()
    assert done["status"] == "completed"
    assert "Fotossíntese" in done["result_json"]["summary"]

    # Cancel check
    t2 = client.post(
        "/api/v1/tasks",
        json={"type": "research_topic", "title": "Cancelar esta", "payload": {"topic": "Água"}},
        headers=auth_headers,
    ).json()
    cancelled = client.post(f"/api/v1/tasks/{t2['id']}/cancel", headers=auth_headers).json()
    assert cancelled["status"] == "cancelled"
