"""Regressões encontradas na revisão de código."""

from __future__ import annotations

import asyncio
import httpx
import pytest

from app.adapters.llm import ModelAdapterError, OpenAICompatibleAdapter
import app.worker as worker_module


def test_enqueue_log_references_task(client, auth_headers):
    task = client.post("/api/v1/tasks", json={"title": "x"}, headers=auth_headers).json()
    logs = client.get("/api/v1/logs", headers=auth_headers).json()
    assert logs[0]["task_id"] == task["id"]


def test_cancel_survives_worker_error(client, auth_headers, isolated_db, monkeypatch: pytest.MonkeyPatch):
    task = client.post("/api/v1/tasks", json={"title": "x"}, headers=auth_headers).json()

    async def cancel_then_fail(_topic):
        client.post(f"/api/v1/tasks/{task['id']}/cancel", headers=auth_headers)
        raise RuntimeError("rede")

    monkeypatch.setattr(worker_module, "fetch_wikipedia_summary", cancel_then_fail)
    with isolated_db() as db:
        asyncio.run(worker_module.run_once(db))
    assert client.get(f"/api/v1/tasks/{task['id']}", headers=auth_headers).json()["status"] == "cancelled"


@pytest.mark.parametrize("body", ["<html>", "[]", '{"choices": [{"message": null}]}'])
def test_malformed_model_response_is_adapter_error(body, monkeypatch: pytest.MonkeyPatch):
    real = httpx.AsyncClient
    transport = httpx.MockTransport(lambda _r: httpx.Response(200, text=body))
    monkeypatch.setattr(httpx, "AsyncClient", lambda **_kw: real(transport=transport))
    with pytest.raises(ModelAdapterError):
        asyncio.run(OpenAICompatibleAdapter("http://x", "k", "m", 5).chat([]))


def test_service_worker_served_at_root(client):
    resp = client.get("/sw.js")
    assert resp.status_code == 200
    assert "javascript" in resp.headers["content-type"]


def test_orphaned_running_task_is_requeued(client, auth_headers, isolated_db):
    task = client.post("/api/v1/tasks", json={"title": "x"}, headers=auth_headers).json()
    with isolated_db() as db:
        assert worker_module.claim_next_task(db)
        worker_module.requeue_orphaned_tasks(db)
    assert client.get(f"/api/v1/tasks/{task['id']}", headers=auth_headers).json()["status"] == "queued"


def test_start_env_is_local_and_ollama_ready():
    import start

    text = start.env_text("tok", "qwen2.5:3b")
    assert "DATABASE_URL=sqlite:///kwisatz.db" in text
    assert "LLM_API_KEY=ollama" in text and "LLM_MODEL=qwen2.5:3b" in text
