"""Ferramentas que o agente executa. Nenhuma roda comandos nem toca no disco."""

from __future__ import annotations

import ast
import asyncio
import ipaddress
import math
import operator
import re
import socket
from urllib.parse import urljoin, urlsplit

import httpx

from app.research import _HEADERS, _clean

MAX_PAGE_BYTES = 500_000
_OPS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow,
    ast.UAdd: operator.pos, ast.USub: operator.neg,
}
_FUNCS = {n: getattr(math, n) for n in ("sqrt", "log", "log10", "exp", "sin", "cos", "tan")}
_NAMES = {"pi": math.pi, "e": math.e}


def calculate(expression: str) -> str:
    """Avalia uma conta por AST, sem eval. Em float: estoura em vez de travar a máquina."""

    def walk(node):
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return float(node.value)
        if isinstance(node, ast.Name) and node.id in _NAMES:
            return _NAMES[node.id]
        if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
            return _OPS[type(node.op)](walk(node.left), walk(node.right))
        if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
            return _OPS[type(node.op)](walk(node.operand))
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCS
                and not node.keywords):
            return _FUNCS[node.func.id](*[walk(a) for a in node.args])
        raise ValueError("expressão não permitida")

    try:
        value = walk(ast.parse(expression.strip().replace("^", "**")[:300], mode="eval").body)
        return f"{value:.12g}" if isinstance(value, float) else "Erro na conta: resultado não é real."
    except (SyntaxError, ValueError, TypeError, ArithmeticError, RecursionError) as exc:
        return f"Erro na conta: {exc}"


async def _is_public(url: str) -> bool:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return False
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(parts.hostname, None, type=socket.SOCK_STREAM)
        return all(ipaddress.ip_address(i[4][0].split("%")[0]).is_global for i in infos)
    except (OSError, ValueError):
        return False


async def read_page(url: str) -> str:
    """Texto de uma página pública. Cada redirecionamento é validado de novo (contra SSRF)."""
    # shortcut: o DNS é resolvido de novo na conexão (DNS rebinding); fixar o IP se o agente
    # passar a ler URLs que não vieram do usuário nem da busca.
    try:
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=False) as client:
            for _ in range(4):
                if not await _is_public(url):
                    return "Endereço recusado: só páginas públicas."
                async with client.stream("GET", url, headers=_HEADERS) as resp:
                    if resp.is_redirect:
                        url = urljoin(url, resp.headers.get("location", ""))
                        continue
                    resp.raise_for_status()
                    kind = resp.headers.get("content-type", "")
                    if not any(t in kind for t in ("text/", "json", "xml")):
                        return f"Conteúdo não é texto ({kind})."
                    body = b""
                    async for chunk in resp.aiter_bytes():
                        body += chunk
                        if len(body) >= MAX_PAGE_BYTES:
                            break
                    text = body[:MAX_PAGE_BYTES].decode(resp.encoding or "utf-8", "replace")
                    text = re.sub(r"(?is)<(script|style|noscript)\b.*?</\1>", " ", text)
                    return f"<{url}>\n{_clean(text, 3000)}"
            return "Redirecionamentos demais."
    except (httpx.HTTPError, LookupError) as exc:
        return f"Não foi possível ler a página: {exc}"
