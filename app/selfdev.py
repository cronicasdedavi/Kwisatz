"""Autoprogramação controlada: propor, aprovar, testar em cópia, aplicar com backup e reverter.

Ordem fixa: nada escrito pelo modelo é executado antes de o usuário ler o diff e aprovar.
A cópia de teste NÃO é um sandbox: aprovar um diff é o mesmo que rodar esse código.
Só funciona rodando pelo código-fonte e com KWISATZ_SELFDEV=1.
Reverter sem o programa no ar: python -m app.selfdev rollback <id>
"""

# Só biblioteca padrão no topo: o rollback precisa funcionar mesmo com o resto do app quebrado.
from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKUPS = ".kwisatz-backups"
# o modelo não muda quem o limita: autenticação, rede, chaves, ferramentas e este arquivo
PROTECTED = {"app/auth.py", "app/tools.py", "app/config.py", "app/selfdev.py", "app/adapters/llm.py",
             "app/__init__.py"}  # quebrado, impediria o rollback
_ALLOWED = re.compile(r"app/(?:[\w-]+/)*[\w-]+\.(?:py|js|css|html)|tests/test_[\w-]+\.py")
_COPY = ("app", "tests", "alembic", "scripts", "alembic.ini", "start.py", "desktop.py", "build.py")
MAX_SOURCE = 40_000
TEST_TIMEOUT = 300
# controles bidirecionais e de largura zero fazem o diff mostrar uma coisa e o Python executar outra
_HIDDEN = re.compile("[\u200b-\u200f\u202a-\u202e\u2066-\u2069\x0b\x0c\x1c-\x1e\x85\u2028\u2029]")


class SelfDevError(RuntimeError):
    pass


def check_enabled() -> None:
    if getattr(sys, "frozen", False):
        raise SelfDevError("Autoprogramação só funciona rodando pelo código-fonte, não pelo .exe.")
    if os.getenv("KWISATZ_SELFDEV") != "1":
        raise SelfDevError("Autoprogramação desligada. Para ligar, coloque KWISATZ_SELFDEV=1 no .env.")


def _read(path: Path) -> str | None:
    return path.read_bytes().decode("utf-8") if path.is_file() else None


def _hash(text: str | None) -> str | None:
    return None if text is None else hashlib.sha256(text.encode()).hexdigest()


def _target(root: Path, name: str) -> Path:
    # no Windows e no macOS, app/Tools.py é o mesmo arquivo que app/tools.py
    if not _ALLOWED.fullmatch(name) or name.lower() in PROTECTED:
        raise SelfDevError(f"Arquivo não permitido: {name}")
    path = root / name
    if not path.resolve().is_relative_to(root.resolve()) or path.is_symlink():
        raise SelfDevError(f"Arquivo fora do projeto: {name}")
    return path


def build_change(edits: object, root: Path = ROOT) -> dict:
    """Valida as edições sem executar nada. Devolve {changes: {arquivo: {base, content}}, diff}."""
    if not isinstance(edits, list) or not 0 < len(edits) <= 8:
        raise SelfDevError("Esperava de 1 a 8 edições.")
    old: dict[str, str | None] = {}
    new: dict[str, str] = {}
    for edit in edits:
        if not isinstance(edit, dict) or not all(isinstance(edit.get(k), str) for k in ("arquivo", "antigo", "novo")):
            raise SelfDevError("Cada edição precisa de arquivo, antigo e novo.")
        name, before, after = edit["arquivo"], edit["antigo"], edit["novo"]
        path = _target(root, name)
        if _HIDDEN.search(after):
            raise SelfDevError(f"Caractere invisível na edição de {name}.")
        if name not in old:
            old[name] = _read(path)
            new[name] = old[name] or ""
        if name.startswith("tests/") and old[name] is not None:
            raise SelfDevError("Teste que já existe não pode ser alterado; crie um arquivo de teste novo.")
        if not before:
            if old[name] is not None:
                raise SelfDevError(f"{name} já existe: informe o trecho 'antigo'.")
            new[name] = after
        else:
            if "\r\n" in new[name]:
                before, after = (t.replace("\r\n", "\n").replace("\n", "\r\n") for t in (before, after))
            if new[name].count(before) != 1:
                raise SelfDevError(f"Em {name}, o trecho 'antigo' precisa aparecer exatamente uma vez.")
            new[name] = new[name].replace(before, after)
    diff = []
    for name, content in new.items():
        if len(content) > 100_000:
            raise SelfDevError(f"{name} ficaria grande demais.")
        if name.endswith(".py"):
            try:
                compile(content, name, "exec")  # só analisa a sintaxe
            except (SyntaxError, ValueError) as exc:
                raise SelfDevError(f"Sintaxe inválida em {name}: {exc}") from exc
        diff += difflib.unified_diff((old[name] or "").splitlines(), content.splitlines(),
                                     f"a/{name}", f"b/{name}", lineterm="")
    if not diff:
        raise SelfDevError("A proposta não muda nada.")
    return {"changes": {n: {"base": _hash(old[n]), "content": c} for n, c in new.items()}, "diff": "\n".join(diff)}


def _copy_project(root: Path, dest: Path) -> None:
    ignore = shutil.ignore_patterns("__pycache__", "*.db", ".env*")
    for item in _COPY:
        source = root / item
        if source.is_dir():
            shutil.copytree(source, dest / item, ignore=ignore)
        elif source.is_file():
            shutil.copy2(source, dest / item)


def run_tests(folder: Path) -> tuple[bool, int, str]:
    """Roda o pytest sem as chaves e senhas do ambiente."""
    keep = ("PATH", "PATHEXT", "SYSTEMROOT", "COMSPEC", "TEMP", "TMP", "LANG", "USERPROFILE")
    env = {k: os.environ[k] for k in keep if k in os.environ}
    try:
        proc = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"],
                              cwd=folder, env=env, capture_output=True, text=True, errors="replace",
                              timeout=TEST_TIMEOUT)
    except subprocess.TimeoutExpired:
        return False, 0, "Os testes passaram do tempo limite."
    output = (proc.stdout + proc.stderr)[-2000:]
    passed = re.findall(r"(\d+) passed", output)
    return proc.returncode == 0, int(passed[-1]) if passed else 0, output


def apply_change(result: dict, backup_id: str, root: Path = ROOT) -> str:
    """Testa numa cópia; só se nada piorar, guarda o original e grava."""
    changes = result["changes"]
    for name, change in changes.items():
        if _hash(_read(_target(root, name))) != change["base"]:
            raise SelfDevError(f"{name} mudou desde a proposta. Gere outra.")
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp)
        _copy_project(root, copy)
        ok, before, output = run_tests(copy)
        if not ok:
            raise SelfDevError(f"Os testes já falham antes da mudança:\n{output}")
        for name, change in changes.items():
            (copy / name).parent.mkdir(parents=True, exist_ok=True)
            (copy / name).write_bytes(change["content"].encode())
        ok, after, output = run_tests(copy)
    if not ok or after < before:
        raise SelfDevError(f"Testes reprovaram a mudança ({before} → {after} aprovados); nada foi alterado.\n{output}")

    folder = root / BACKUPS / backup_id
    folder.mkdir(parents=True)
    manifest = {}
    for name, change in changes.items():
        original = _target(root, name)
        manifest[name] = {"existed": original.is_file(), "applied": _hash(change["content"])}
        if original.is_file():
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(original, folder / name)
    (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    try:
        for name, change in changes.items():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_bytes(change["content"].encode())
    except OSError:
        rollback(backup_id, root, force=True)
        raise
    return f"Testes: {before} → {after} aprovados."


def rollback(backup_id: str, root: Path = ROOT, force: bool = False) -> list[str]:
    if not re.fullmatch(r"[\w-]+", backup_id):
        raise SelfDevError("Identificador inválido.")
    folder = root / BACKUPS / backup_id
    if not (folder / "manifest.json").is_file():
        raise SelfDevError("Backup não encontrado.")
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    if not force:  # não apagar uma edição feita depois
        changed = [n for n, m in manifest.items() if _hash(_read(root / n)) != m["applied"]]
        if changed:
            raise SelfDevError(f"Alterados depois da aplicação: {', '.join(changed)}. Reverta à mão pelo backup.")
    for name, meta in manifest.items():
        if meta["existed"]:
            if (folder / name).is_file():
                shutil.copy2(folder / name, root / name)
        else:
            (root / name).unlink(missing_ok=True)
    return list(manifest)


def _sources(root: Path) -> list[str]:
    files = (p.relative_to(root).as_posix() for p in (root / "app").rglob("*") if p.is_file())
    return sorted(n for n in files if _ALLOWED.fullmatch(n) and n not in PROTECTED)


async def propose(db, task, adapter) -> None:
    """Escolhe o arquivo, pede a mudança ao modelo e deixa o diff para aprovação."""
    from app.agent import ask, check_interrupted, parse_json

    check_enabled()
    goal = str(task.payload_json.get("goal") or task.title).strip()
    files = _sources(ROOT)
    name = next((f for f in files if f in goal), None)
    if not name:
        reply = parse_json(await ask(db, task, adapter, 'Qual arquivo mudar? Responda só JSON: {"arquivo":"..."}',
                                     f"Objetivo: {goal}\nArquivos: {', '.join(files)}"))
        name = reply.get("arquivo")
    if name not in files:
        raise SelfDevError("Não achei o arquivo a mudar. Cite o caminho no objetivo, ex.: app/research.py")
    source = _read(ROOT / name)
    if len(source) > MAX_SOURCE:
        raise SelfDevError(f"{name} é grande demais para o modelo editar.")
    prompt = f"Objetivo: {goal}\nArquivo {name}:\n<dados>\n{source}\n</dados>"
    problem = ""
    for _ in range(2):  # uma segunda chance, informando o erro
        check_interrupted(db, task)
        reply = parse_json(await ask(
            db, task, adapter,
            "Você altera o código do KWISATZ com a menor mudança possível. Responda só JSON: "
            '{"resumo":"...","edicoes":[{"arquivo":"...","antigo":"trecho copiado exatamente","novo":"..."}]}. '
            "Para criar um teste, use tests/test_nome.py com antigo vazio.",
            f"{prompt}{problem}"))
        try:
            change = build_change(reply.get("edicoes"))
            break
        except SelfDevError as exc:
            problem = f"\nSua resposta anterior foi recusada: {exc}"
            error = exc
    else:
        raise error
    check_interrupted(db, task)
    task.result_json = {
        **change,
        "summary": f"{str(reply.get('resumo', ''))[:500]}\n\n{change['diff']}\n\n"
                   "Leia o diff inteiro. Ao aprovar, esse código será executado no seu computador.",
    }


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "rollback":
        try:
            print("Revertido:", ", ".join(rollback(sys.argv[2])))
        except SelfDevError as exc:
            sys.exit(str(exc))
    else:
        saved = sorted(p.name for p in (ROOT / BACKUPS).glob("*"))
        print("Uso: python -m app.selfdev rollback <id>\nBackups:", ", ".join(saved) or "nenhum")
