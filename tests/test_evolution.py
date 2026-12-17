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
