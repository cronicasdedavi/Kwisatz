"""Ferramentas que o agente executa. Nenhuma roda comandos nem toca no disco."""

from __future__ import annotations

import ast
import asyncio
import ipaddress
import math
import operator
import re
import socket
from html.parser import HTMLParser
from urllib.parse import urljoin

import httpx

from app.research import _HEADERS

MAX_PAGE_BYTES = 500_000
# NAT64: o IPv4 vem embutido, inclusive o da própria máquina, e is_global o aceita
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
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


# só o que é claramente conta: "-" e "/" exigem espaços (datas e intervalos ficam de fora)
_NUM = r"\d+(?:,\d+)?"
_SUM_RE = re.compile(rf"(?<![\w.,(/^%-]){_NUM}(?:(?:\s*[*×÷+^]\s*|\s+[-/x]\s+){_NUM})+(?![\w(%)/^-]|[.,]\d)")


def calculations(text: str) -> list[tuple[str, str]]:
    """Contas escritas no texto, já resolvidas. Modelo pequeno erra aritmética; isto não."""
    found = []
    for expression in _SUM_RE.findall(text)[:5]:
        normal = expression.replace(",", ".").replace("×", "*").replace("x", "*").replace("÷", "/")
        result = calculate(normal)
        if not result.startswith("Erro") and "e" not in result:  # além de 12 dígitos perderia exatidão
            found.append((expression, result.replace(".", ",")))
    return found


async def _public_ips(host: str) -> list[str]:
    """IPs do host, só se TODOS forem públicos; senão, lista vazia."""
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
        ips = list(dict.fromkeys(i[4][0] for i in infos))
        for raw in ips:
            ip = ipaddress.ip_address(raw.split("%")[0])
            ip = getattr(ip, "ipv4_mapped", None) or ip
            if not ip.is_global or ip.is_multicast or ip in _NAT64:
                return []
        return ips
    except (OSError, ValueError):
        return []


class _Text(HTMLParser):
    """Só o texto visível. Uma regex aqui travava por minutos com muitos <script> sem fechamento."""

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._hidden = None

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript"):
            self._hidden = tag

    def handle_endtag(self, tag):
        if tag == self._hidden:
            self._hidden = None

    def handle_data(self, data):
        if not self._hidden:
            self.parts.append(data)


def _visible_text(html: str) -> str:
    parser = _Text()
    parser.feed(html)
    parser.close()
    return " ".join(" ".join(parser.parts).split())[:3000]


async def _fetch(target: httpx.URL, host: str, ip: str) -> tuple[str | None, str]:
    """Um pedido ao IP já validado (sem nova consulta DNS). Devolve (redirecionamento, texto).

    Host e SNI continuam com o nome original, então o certificado é conferido contra ele.
    trust_env=False: um proxy do sistema resolveria o nome de novo por conta própria.
    """
    async with httpx.AsyncClient(timeout=15.0, follow_redirects=False, trust_env=False) as client:
        async with client.stream("GET", target.copy_with(host=ip),
                                 headers={**_HEADERS, "Host": target.netloc.decode("ascii")},
                                 extensions={"sni_hostname": host}) as resp:
            if resp.is_redirect:
                return resp.headers.get("location", ""), ""
            resp.raise_for_status()
            kind = resp.headers.get("content-type", "")
            if not any(t in kind for t in ("text/", "json", "xml")):
                return None, f"Conteúdo não é texto ({kind})."
            body = b""
            async for chunk in resp.aiter_bytes():
                body += chunk
                if len(body) >= MAX_PAGE_BYTES:
                    break
            text = body[:MAX_PAGE_BYTES].decode(resp.encoding or "utf-8", "replace")
            if "html" in kind:
                text = _visible_text(text)
            return None, f"<{target}>\n{text[:3000]}"


async def _follow(url: str) -> str:
    for _ in range(4):
        target = httpx.URL(url)
        host = target.raw_host.decode("ascii")
        ips = await _public_ips(host) if target.scheme in ("http", "https") and host else []
        if not ips:
            return "Endereço recusado: só páginas públicas."
        for ip in ips:
            try:
                location, text = await _fetch(target, host, ip)
                break
            except (httpx.ConnectError, httpx.ConnectTimeout):
                if ip == ips[-1]:  # ex.: IPv6 sem rota; só desiste depois do último
                    raise
        if location is None:
            return text
        url = urljoin(str(target), location)
    return "Redirecionamentos demais."


async def read_page(url: str) -> str:
    """Texto de uma página pública. Cada redirecionamento é validado de novo (contra SSRF)."""
    try:
        # prazo total: o timeout do httpx é por leitura, e um servidor lento seguraria o worker
        return await asyncio.wait_for(_follow(url), timeout=40)
    except (httpx.HTTPError, httpx.InvalidURL, LookupError, UnicodeError, ValueError, TimeoutError) as exc:
        return f"Não foi possível ler a página: {type(exc).__name__}: {exc}"
