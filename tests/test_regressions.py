"""Regressões encontradas na revisão de código."""

from __future__ import annotations

from datetime import timedelta

import asyncio
import httpx
import pytest

from app.adapters.llm import LLMResponse, ModelAdapterError, OpenAICompatibleAdapter
import app.main as main_module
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
        claimed = worker_module.claim_next_task(db)
        worker_module.requeue_orphaned_tasks(db)  # acabou de dar sinal: é de um worker vivo
        db.refresh(claimed)
        assert claimed.status == "running"
        claimed.updated_at = worker_module.utcnow() - timedelta(seconds=worker_module.STALE_SECONDS + 1)
        db.commit()
        worker_module.requeue_orphaned_tasks(db)
    assert client.get(f"/api/v1/tasks/{task['id']}", headers=auth_headers).json()["status"] == "queued"


def test_start_env_is_local_and_ollama_ready():
    import start

    text = start.env_text("tok", "qwen2.5:3b")
    assert "DATABASE_URL=sqlite:///kwisatz.db" in text
    assert "LLM_API_KEY=ollama" in text and "LLM_MODEL=qwen2.5:3b" in text


def test_title_history_limit_and_delete(client, auth_headers, monkeypatch: pytest.MonkeyPatch):
    sent: list = []

    class Adapter:
        async def chat(self, messages, model=None):
            sent[:] = messages
            return LLMResponse(content="ok", model="m", duration_ms=1)

    monkeypatch.setattr(main_module, "get_model_adapter", lambda: Adapter())
    cid = client.post("/api/v1/conversations", json={}, headers=auth_headers).json()["id"]
    url = f"/api/v1/conversations/{cid}"
    for i in range(15):
        client.post(f"{url}/messages", json={"content": f"pergunta {i}"}, headers=auth_headers)

    assert client.get("/api/v1/conversations", headers=auth_headers).json()[0]["title"] == "pergunta 0"
    assert len(sent) == main_module.HISTORY_LIMIT + 1  # + system
    assert sent[-1]["content"] == "pergunta 14"

    assert client.delete(url, headers=auth_headers).status_code == 204
    assert client.get(f"{url}/messages", headers=auth_headers).status_code == 404


def test_wikipedia_searches_before_summary(monkeypatch: pytest.MonkeyPatch):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/w/api.php":
            return httpx.Response(200, json={"query": {"search": [{"title": "TCP/IP"}]}})
        assert request.url.raw_path.endswith(b"/summary/TCP%2FIP")
        return httpx.Response(200, json={"title": "TCP/IP", "extract": "Protocolos."})

    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **_kw: real(transport=httpx.MockTransport(handler)))
    result = asyncio.run(worker_module.fetch_wikipedia_summary("como funciona o tcp ip"))
    assert result["extract"] == "Protocolos."


def test_lan_mode_requires_strong_token():
    import start

    assert start.bind_host(False, "") == "127.0.0.1"
    assert start.bind_host(True, "a" * 16) == "0.0.0.0"
    for weak in ("", "curto", "troque-por-um-token-seguro"):
        with pytest.raises(SystemExit):
            start.bind_host(True, weak)


def test_desktop_prepare_creates_config_once(tmp_path, monkeypatch: pytest.MonkeyPatch):
    import desktop

    for name in ("KWISATZ_AUTH_TOKEN", "DATABASE_URL", "LLM_BASE_URL", "LLM_API_KEY",
                 "LLM_MODEL", "LLM_TIMEOUT_SECONDS", "KWISATZ_CELULAR"):
        monkeypatch.setenv(name, "")  # monkeypatch restaura o que o .env sobrescrever
    monkeypatch.setattr(desktop.start, "ollama_models", lambda: None)
    monkeypatch.setattr("builtins.input", lambda _msg: "s")

    token = desktop.prepare(tmp_path)
    assert len(token) >= 12 and desktop.prepare(tmp_path) == token
    assert "KWISATZ_CELULAR=1" in (tmp_path / ".env").read_text(encoding="utf-8")
