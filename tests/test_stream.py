"""Chat aos pedaços: entrega, gravação, troca de rota e falha."""

import json

import httpx
import pytest

from app import main as main_module
from app.adapters.llm import ModelRouter, ModelAdapterError, OpenAICompatibleAdapter


def sse(*pieces):
    lines = [f"data: {json.dumps({'choices': [{'delta': {'content': p}}]})}\n\n" for p in pieces]
    return "".join(lines) + "data: [DONE]\n\n"


@pytest.fixture()
def chat(client, auth_headers, monkeypatch):
    def use(handler, models=("m1",)):
        real = httpx.AsyncClient
        monkeypatch.setattr(httpx, "AsyncClient", lambda **_k: real(transport=httpx.MockTransport(handler)))
        adapter = OpenAICompatibleAdapter("https://x.invalid/v1", "k", models[0], 5)
        router = ModelRouter([(adapter, m) for m in models])
        monkeypatch.setattr(main_module, "get_model_adapter", lambda *a, **k: router)

    cid = client.post("/api/v1/conversations", headers=auth_headers, json={}).json()["id"]

    def send(text):
        resp = client.post(f"/api/v1/conversations/{cid}/stream", headers=auth_headers, json={"content": text})
        return [json.loads(line) for line in resp.text.splitlines()]

    def history():
        return [(m["role"], m["content"]) for m in
                client.get(f"/api/v1/conversations/{cid}/messages", headers=auth_headers).json()]

    return use, send, history


def test_pieces_arrive_and_are_saved_and_first_route_failure_falls_back(chat):
    use, send, history = chat

    def handler(request):
        if json.loads(request.content)["model"] == "m1":
            return httpx.Response(500, text="quebrou")
        return httpx.Response(200, text=sse("Olá", ", Davi"))

    use(handler, ("m1", "m2"))
    assert send("oi") == [{"text": "Olá"}, {"text": ", Davi"}]
    assert history() == [("user", "oi"), ("assistant", "Olá, Davi")]


def test_failure_reports_error_and_leaves_no_orphan_question(chat):
    use, send, history = chat
    use(lambda _r: httpx.Response(500, text="quebrou"))
    for _ in range(2):
        assert "quebrou" in send("oi")[0]["error"]
    assert history() == []


def test_memory_command_answers_without_model(chat):
    use, send, _history = chat
    assert "Memória salva" in send("/lembrar gosto de Python")[0]["text"]
