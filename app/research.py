"""Pesquisa em fontes públicas sem chave. Todo resultado é dado não confiável."""

from __future__ import annotations

import asyncio
import os
import re
from html import unescape

import httpx

_HEADERS = {"User-Agent": "KWISATZ/0.2 (personal-ai-agent)"}


def _clean(text: str | None) -> str:
    plain = unescape(re.sub(r"<[^>]+>", " ", text or "")).replace("<", "‹")  # não fecha <dados>
    return " ".join(plain.split())[:900]


def _wikipedia(data: dict) -> list[tuple[str, str, str]]:
    pages = data.get("query", {}).get("pages", {}).values()
    return [
        (p["title"], f"https://pt.wikipedia.org/?curid={p['pageid']}", p.get("extract", ""))
        for p in sorted(pages, key=lambda p: p.get("index", 0))
    ]


def _hackernews(data: dict) -> list[tuple[str, str, str]]:
    return [
        (h["title"], h.get("url") or f"https://news.ycombinator.com/item?id={h['objectID']}", "")
        for h in data["hits"]
    ]


def _github(data: dict) -> list[tuple[str, str, str]]:
    return [(r["full_name"], r["html_url"], r.get("description") or "") for r in data["items"]]


def _searxng(data: dict) -> list[tuple[str, str, str]]:
    return [(r["title"], r["url"], r.get("content", "")) for r in data["results"]]


def _sources(query: str) -> list[tuple[str, str, dict, object]]:
    sources = [
        ("wikipedia", "https://pt.wikipedia.org/w/api.php",
         {"action": "query", "generator": "search", "gsrsearch": query, "gsrlimit": 3, "prop": "extracts",
          "exintro": 1, "explaintext": 1, "exlimit": 3, "format": "json"}, _wikipedia),
        ("hackernews", "https://hn.algolia.com/api/v1/search",
         {"query": query, "tags": "story", "hitsPerPage": 3}, _hackernews),
        ("github", "https://api.github.com/search/repositories", {"q": query, "per_page": 3}, _github),
    ]
    if url := os.getenv("SEARXNG_URL", "").rstrip("/"):  # busca geral, opcional
        sources.insert(0, ("searxng", f"{url}/search", {"q": query, "format": "json"}, _searxng))
    return sources


_ASK = re.compile(
    r"^(?:(?:por favor|me|explique|pesquise|resuma|descreva|fale|sobre|o que (?:é|são)|como funcionam?|o|a|os|as)\b,? *)+",
    re.IGNORECASE,
)


def search_terms(goal: str) -> str:
    """Tira o pedido ('explique o que é...') e deixa o assunto, que é o que a busca acha."""
    return _ASK.sub("", goal.strip()).strip(" ?.!") or goal


async def search(query: str) -> tuple[list[dict], list[str]]:
    """Devolve (resultados, fontes que falharam). Uma fonte fora do ar não derruba as outras."""
    query = " ".join(query.split())[:200]

    async def one(client, name, url, params, parse):
        try:
            resp = await client.get(url, params=params, headers=_HEADERS)
            resp.raise_for_status()
            return name, [
                {"source": name, "title": _clean(t), "url": u, "snippet": _clean(s)}
                for t, u, s in parse(resp.json())[:3]
                if str(u).startswith(("http://", "https://"))
            ]
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            return name, None

    async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
        answers = await asyncio.gather(*(one(client, *source) for source in _sources(query)))
    results = [item for _, items in answers if items for item in items]
    return results, [name for name, items in answers if items is None]
