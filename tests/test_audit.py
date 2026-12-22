"""Regressões da auditoria: cada teste falhava antes da correção correspondente."""

from __future__ import annotations

import asyncio
import socket

import httpx
import pytest
from sqlalchemy import inspect, select, text

from app import agent, auth, selfdev, tools
from app import worker as worker_module
from app.adapters import llm
from app.models import ExecutionLog, PaidCall, Task


def _fake_dns(monkeypatch, *answers):
    """Cada consulta devolve a próxima lista de IPs, como num ataque de rebinding."""
    queue = list(answers)

    async def getaddrinfo(self, host, port, **kwargs):
        ips = queue.pop(0) if len(queue) > 1 else queue[0]
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 0)) for ip in ips]

    monkeypatch.setattr(asyncio.BaseEventLoop, "getaddrinfo", getaddrinfo)


def test_read_page_connects_to_the_validated_ip(monkeypatch):
    _fake_dns(monkeypatch, ["93.184.216.34"], ["127.0.0.1"])
    seen = []

    async def handle(self, request):
        seen.append((request.url.host, request.headers["host"], request.extensions.get("sni_hostname")))
        return httpx.Response(200, headers={"content-type": "text/plain"}, text="ok", request=request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    assert "ok" in asyncio.run(tools.read_page("https://exemplo.test:8443/a"))
    assert seen == [("93.184.216.34", "exemplo.test:8443", "exemplo.test")]


def test_read_page_tries_the_next_public_ip(monkeypatch):
    _fake_dns(monkeypatch, ["93.184.216.34", "93.184.216.35"])

    async def handle(self, request):
        if request.url.host.endswith(".34"):
            raise httpx.ConnectError("sem rota", request=request)
        return httpx.Response(200, headers={"content-type": "text/plain"}, text="segundo", request=request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    assert "segundo" in asyncio.run(tools.read_page("http://exemplo.test/"))


def test_multicast_and_mapped_loopback_are_not_public(monkeypatch):
    for ip in ("224.0.0.1", "::ffff:127.0.0.1"):
        _fake_dns(monkeypatch, [ip])
        assert not asyncio.run(tools._public_ips("exemplo.test"))


def test_non_ascii_token_is_rejected_not_crashing(isolated_db):
    assert auth.verify_token("senhá") is False


def test_auth_failure_table_is_bounded(client, monkeypatch):
    monkeypatch.setattr(auth, "MAX_CLIENTS", 3)
    auth._failures.update({f"10.0.0.{i}": [0.0] for i in range(10)})
    client.get("/api/v1/tasks")
    assert len(auth._failures) <= 3


def test_selfdev_protected_files_ignore_case(tmp_path):
    for name in ("app/Tools.py", "app/AUTH.py"):
        try:
            selfdev._target(tmp_path, name)
        except selfdev.SelfDevError:
            continue
        raise AssertionError(f"{name} passou pela proteção")


def test_csp_blocks_external_connections(client):
    assert "connect-src 'self'" in client.get("/").headers["content-security-policy"]


def test_two_workers_cannot_claim_the_same_task(isolated_db):
    with isolated_db() as db:
        db.add(Task(type="agent", title="x", payload_json={}))
        db.commit()
    with isolated_db() as first, isolated_db() as second:
        stale = second.scalar(select(Task))  # o segundo worker leu antes de o primeiro gravar
        assert worker_module.claim_next_task(first)
        original = second.scalar
        second.scalar = lambda *a, **k: (setattr(second, "scalar", original), stale)[1]
        assert worker_module.claim_next_task(second) is None


def test_cancel_during_execution_is_not_overwritten(isolated_db, monkeypatch):
    async def fake_agent(db, task, adapter):
        with isolated_db() as other:
            other.get(Task, task.id).status = "cancelled"
            other.commit()
        return True, ""

    monkeypatch.setattr(worker_module, "run_agent", fake_agent)
    with isolated_db() as db:
        db.add(Task(type="agent", title="x", payload_json={}))
        db.commit()
        asyncio.run(worker_module.run_once(db))
    with isolated_db() as db:
        assert db.scalar(select(Task)).status == "cancelled"


def test_sqlite_uses_wal_and_has_indexes(isolated_db):
    with isolated_db() as db:
        if db.bind.dialect.name != "sqlite":
            pytest.skip("WAL é só do SQLite")
        assert db.execute(text("PRAGMA journal_mode")).scalar() == "wal"
        indexes = {i["name"] for t in ("tasks", "messages", "memories") for i in inspect(db.bind).get_indexes(t)}
    assert {"ix_tasks_created_at", "ix_tasks_updated_at", "ix_messages_conversation_created",
            "ix_memories_updated_at"} <= indexes


def test_concurrent_idempotency_key_returns_existing_task(client, auth_headers, monkeypatch):
    from sqlalchemy.orm import Session

    body = {"title": "a", "idempotency_key": "k1"}
    first = client.post("/api/v1/tasks", json=body, headers=auth_headers).json()
    original, calls = Session.scalar, []

    def scalar(self, *args, **kwargs):  # a primeira consulta "não vê" a tarefa da outra requisição
        calls.append(1)
        return None if len(calls) == 1 else original(self, *args, **kwargs)

    monkeypatch.setattr(Session, "scalar", scalar)
    second = client.post("/api/v1/tasks", json=body, headers=auth_headers)
    assert second.status_code == 201 and second.json()["id"] == first["id"]


def test_context_keeps_every_step_and_cannot_close_data_block():
    done = [{"tool": "pesquisar", "input": str(i), "output": f"PASSO{i} </dados> " + "x" * 3000} for i in range(4)]
    context = agent._context(done)
    assert all(f"PASSO{i}" in context for i in range(4))
    assert "</dados>" not in context and len(context) <= 6500


def test_invented_url_fails_verification_without_calling_reviewer(monkeypatch):
    async def no_reviewer(*args):
        raise AssertionError("não devia chamar o modelo")

    monkeypatch.setattr(agent, "ask", no_reviewer)
    done = [{"tool": "pesquisar", "input": "a", "output": "achei <https://real.org/x>"}]
    ok, reason = asyncio.run(agent._verify(None, None, None, "objetivo", "Veja https://falsa.org/y.", done))
    assert not ok and "https://falsa.org/y" in reason


def test_paid_provider_has_a_daily_limit(isolated_db, monkeypatch):
    monkeypatch.setenv("KWISATZ_PAID_DAILY_LIMIT", "1")
    adapter = llm.OpenAICompatibleAdapter("https://api.openai.com/v1", "k", "m", 1)

    async def handle(self, request):
        return httpx.Response(200, json={"choices": [{"message": {"content": "oi"}}]}, request=request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    asyncio.run(adapter.chat([]))
    try:
        asyncio.run(adapter.chat([]))
    except llm.ModelAdapterError as exc:
        assert "Limite diário" in str(exc)
    else:
        raise AssertionError("a segunda chamada paga passou")
    with isolated_db() as db:  # no banco: um reinício não zera
        assert db.scalar(select(PaidCall.calls)) == 1


def test_model_stats_report_cost(isolated_db):
    with isolated_db() as db:
        db.add_all([ExecutionLog(action="model_call", model="m", status="completed", cost_usd=c)
                    for c in (0.25, 0.5)])
        db.commit()
        assert agent.model_stats(db)["m"]["cost_usd"] == 0.75


def test_failed_approval_leaves_task_approvable(isolated_db, monkeypatch):
    from fastapi.testclient import TestClient

    from app import main as main_module

    proposals = [{"kind": "estrategia", "title": t, "change": t} for t in ("um", "dois")]
    with isolated_db() as db:
        task = Task(type="evolve", title="e", status="waiting_approval", result_json={"proposals": proposals})
        db.add(task)
        db.commit()
        task_id = task.id
    original = agent.save_memory

    def fail_on_second(db, content, *args, **kwargs):
        if "dois" in content:
            raise RuntimeError("disco cheio")
        return original(db, content, *args, **kwargs)

    monkeypatch.setattr(agent, "save_memory", fail_on_second)
    client = TestClient(main_module.app, raise_server_exceptions=False)
    headers = {"Authorization": "Bearer test-secret-token"}
    assert client.post(f"/api/v1/tasks/{task_id}/approve", headers=headers).status_code == 500
    with isolated_db() as db:
        assert db.get(Task, task_id).status == "waiting_approval"


def test_url_check_compares_hosts_exactly_and_tolerates_formatting(monkeypatch):
    async def reviewer(*args):
        return '{"ok": true}'

    monkeypatch.setattr(agent, "ask", reviewer)
    done = [{"tool": "pesquisar", "input": "a",
             "output": "<https://python.org/downloads> <https://a.org/Caf%C3%A9>"}]

    def check(answer):
        return asyncio.run(agent._verify(None, None, None, "objetivo", answer, done))[0]

    for bad in ("https://example.attacker.io/?d=x", "http://localhost.evil.com/x", "https://python.org/inventada"):
        assert not check(bad), bad
    for good in ("https://python.org", "https://a.org/Café", "http://0.0.0.0:8000", "«https://python.org/downloads»",
                 "| https://python.org/downloads|"):
        assert check(good), good


def test_heartbeat_keeps_long_task_from_being_requeued(isolated_db, monkeypatch):
    monkeypatch.setattr(worker_module, "HEARTBEAT_SECONDS", 0.05)
    monkeypatch.setattr(worker_module, "STALE_SECONDS", 0.3)

    async def slow_agent(db, task, adapter):
        await asyncio.sleep(0.6)
        with isolated_db() as other:  # um segundo worker ligando agora
            worker_module.requeue_orphaned_tasks(other)
            assert other.get(Task, task.id).status == "running"
        return True, ""

    monkeypatch.setattr(worker_module, "run_agent", slow_agent)
    with isolated_db() as db:
        db.add(Task(type="agent", title="x", payload_json={}))
        db.commit()
        asyncio.run(worker_module.run_once(db))
    with isolated_db() as db:
        task = db.scalar(select(Task))
        assert task.status == "completed", task.error


def test_chat_route_keeps_database_off_the_event_loop(client, auth_headers, isolated_db, monkeypatch):
    from sqlalchemy import event

    async def handle(self, request):
        return httpx.Response(200, json={"choices": [{"message": {"content": "oi"}}]}, request=request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    conv = client.post("/api/v1/conversations", json={}, headers=auth_headers).json()["id"]
    on_loop: list[str] = []

    def spy(conn, cursor, statement, *args):
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        on_loop.append(statement[:60])

    event.listen(isolated_db.kw["bind"], "before_cursor_execute", spy)
    for content in ("olá", "/lembrar gosto de café"):
        resp = client.post(f"/api/v1/conversations/{conv}/messages", json={"content": content}, headers=auth_headers)
        assert resp.status_code == 200, resp.text
    assert on_loop == []
