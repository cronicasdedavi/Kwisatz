"""Roteador, memória, pesquisa e limites acrescentados na auditoria."""

import asyncio
import gzip

import httpx
import pytest

from app.adapters.llm import get_model_adapter
from app.config import get_settings
from app.memory import save_memory
from app.models import Memory
from app.research import search
from app.restore import restore_backup


def test_router_skips_primary_without_key(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "")
    monkeypatch.setenv("OLLAMA_MODEL", "qwen2.5:1.5b")
    router = get_model_adapter(get_settings())
    assert [model for _, model in router._routes] == ["qwen2.5:1.5b"]


def test_plural_matches_singular():
    from app.memory import _tokenize

    assert _tokenize("provas de matemática") & _tokenize("minha prova") == {"prova"}


def test_english_wikipedia_links_point_to_english():
    from app.research import _sources

    parse = next(s[3] for s in _sources("x") if s[0] == "wikipedia_en")
    pages = {"query": {"pages": {"1": {"title": "A", "pageid": 7}}}}
    assert parse(pages)[0][1] == "https://en.wikipedia.org/?curid=7"


def test_task_list_is_bounded(client, auth_headers):
    for i in range(3):
        client.post("/api/v1/tasks", headers=auth_headers, json={"type": "agent", "title": str(i), "payload": {}})
    assert len(client.get("/api/v1/tasks?limit=2", headers=auth_headers).json()) == 2


@pytest.mark.parametrize("content", ["{}", "[]", '{"schema_version": "x", "tasks": []}'])
def test_wrong_file_does_not_wipe_the_database(isolated_db, tmp_path, content):
    path = tmp_path / "errado.json.gz"
    with gzip.open(path, "wt", encoding="utf-8") as fh:
        fh.write(content)
    with isolated_db() as db:
        save_memory(db, "fato importante")
        with pytest.raises(ValueError):
            restore_backup(db, path)
        assert db.query(Memory).count() == 1


def test_example_token_is_refused(client, monkeypatch):
    example = "troque-por-um-token-seguro"
    monkeypatch.setenv("KWISATZ_AUTH_TOKEN", example)
    resp = client.get("/api/v1/tasks", headers={"Authorization": f"Bearer {example}"})
    assert resp.status_code == 401 and "Troque" in resp.json()["detail"]


def test_long_wikipedia_text_does_not_push_other_sources_out(monkeypatch):
    def handler(request):
        if "wikipedia" in request.url.host:
            pages = {str(i): {"title": f"W{i}", "pageid": i, "index": i, "extract": "x " * 600} for i in range(3)}
            return httpx.Response(200, json={"query": {"pages": pages}})
        if "algolia" in request.url.host:
            return httpx.Response(200, json={"hits": [{"title": "H", "url": "https://h.example", "objectID": "1"}]})
        return httpx.Response(200, json={"items": [{"full_name": "g/x", "html_url": "https://github.com/g/x"}]})

    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **_k: real(transport=httpx.MockTransport(handler)))
    results, _ = asyncio.run(search("x"))
    assert [r["source"] for r in results[:4]] == ["wikipedia", "wikipedia_en", "hackernews", "github"]


@pytest.mark.parametrize("ram,model", [(3, "qwen2.5:1.5b"), (8, "qwen2.5:3b"), (16, "qwen2.5:7b"), (None, "qwen2.5:3b")])
def test_default_model_fits_the_computer(ram, model):
    import start

    assert start.default_model(ram) == model
    assert start.ram_gb() is None or start.ram_gb() > 0
