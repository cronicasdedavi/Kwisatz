"""Instala e inicia o KWISATZ sem Docker (SQLite + Ollama): `python start.py`."""

from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
import urllib.request
import venv
import webbrowser
from pathlib import Path
from threading import Timer

ROOT = Path(__file__).resolve().parent
VENV_PYTHON = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
OLLAMA = "http://localhost:11434"
DEFAULT_MODEL = "qwen2.5:7b"
PORT = int(os.getenv("PORT", "8000"))


def ollama_models() -> list[str] | None:
    """Modelos de chat instalados, ou None se o Ollama não estiver respondendo."""
    try:
        with urllib.request.urlopen(f"{OLLAMA}/api/tags", timeout=3) as resp:
            names = [m["name"] for m in json.load(resp)["models"]]
    except (OSError, ValueError, KeyError):
        return None
    return [n for n in names if "embed" not in n]


def env_text(token: str, model: str) -> str:
    return (
        f"KWISATZ_AUTH_TOKEN={token}\n"
        "DATABASE_URL=sqlite:///kwisatz.db\n"
        f"LLM_BASE_URL={OLLAMA}/v1\n"
        "LLM_API_KEY=ollama\n"  # o Ollama ignora, mas o adaptador exige um valor
        f"LLM_MODEL={model}\n"
        "LLM_TIMEOUT_SECONDS=300\n"
    )


def install() -> None:
    """Cria o .venv e instala as dependências quando requirements.txt muda."""
    marker = ROOT / ".venv" / "requirements.installed"
    wanted = (ROOT / "requirements.txt").read_text()
    if marker.exists() and marker.read_text() == wanted:
        return
    print("Instalando dependências (só na primeira vez)...")
    venv.create(ROOT / ".venv", with_pip=True)
    subprocess.check_call([VENV_PYTHON, "-m", "pip", "install", "-q", "-r", "requirements.txt"])
    marker.write_text(wanted)


def main() -> None:
    os.chdir(ROOT)
    install()

    env = ROOT / ".env"
    models = ollama_models()
    if not env.exists():
        env.write_text(env_text(secrets.token_urlsafe(12), (models or [DEFAULT_MODEL])[0]), encoding="utf-8")
    config = dict(
        line.split("=", 1)
        for line in env.read_text(encoding="utf-8-sig").splitlines()
        if "=" in line and not line.startswith("#")
    )

    if config.get("LLM_BASE_URL", "").startswith(OLLAMA):
        model = config.get("LLM_MODEL", "")
        if models is None:
            print("\nAVISO: Ollama não respondeu. Instale em https://ollama.com e deixe-o aberto.")
        elif model not in models and f"{model}:latest" not in models:
            print(f"\nAVISO: modelo ausente. Rode:  ollama pull {model}")

    subprocess.check_call([VENV_PYTHON, "-m", "alembic", "upgrade", "head"])
    worker = subprocess.Popen([VENV_PYTHON, "-m", "app.worker"])
    url = f"http://localhost:{PORT}"
    print(f"\nKWISATZ em {url}\nToken: {config.get('KWISATZ_AUTH_TOKEN', '')}\nPara parar: Ctrl+C\n")
    Timer(2, webbrowser.open, [url]).start()
    try:
        subprocess.call([VENV_PYTHON, "-m", "uvicorn", "app.main:app", "--port", str(PORT)])
    except KeyboardInterrupt:
        pass
    finally:
        worker.terminate()


if __name__ == "__main__":
    main()
