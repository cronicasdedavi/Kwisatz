"""Roteador, memória, pesquisa e limites acrescentados na auditoria."""

from app.adapters.llm import get_model_adapter
from app.config import get_settings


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
