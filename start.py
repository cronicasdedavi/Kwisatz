"""Instala e inicia o KWISATZ sem Docker (SQLite + Ollama): `python start.py`."""

from __future__ import annotations

import json
import os
import secrets
import socket
import subprocess
import sys
import urllib.request
import venv
import webbrowser
from pathlib import Path
from threading import Thread, Timer

ROOT = Path(__file__).resolve().parent
VENV_PYTHON = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
OLLAMA = "http://localhost:11434"
PORT = int(os.getenv("PORT", "8000"))


def ram_gb() -> float | None:
    """Memória total do PC em GB, ou None se o sistema não disser."""
    try:
        if os.name == "nt":
            import ctypes

            class Status(ctypes.Structure):
                _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong)] + [
                    (f"f{i}", ctypes.c_ulonglong) for i in range(6)]

            status = Status(ctypes.sizeof(Status))
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
            return status.total / 2**30
        if sys.platform == "darwin":
            return int(subprocess.check_output(["sysctl", "-n", "hw.memsize"])) / 2**30
        with open("/proc/meminfo") as fh:
            return int(fh.readline().split()[1]) / 2**20
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
        return None


def default_model(ram: float | None) -> str:
    """Maior modelo que cabe com folga; sem saber a memória, o do meio."""
    if ram is not None and ram < 6:
        return "qwen2.5:1.5b"
    if ram is None or ram < 10:
        return "qwen2.5:3b"
    return "qwen2.5:7b"


def ollama_models() -> list[str] | None:
    """Modelos de chat instalados, ou None se o Ollama não estiver respondendo."""
    try:
        with urllib.request.urlopen(f"{OLLAMA}/api/tags", timeout=3) as resp:
            names = [m["name"] for m in json.load(resp)["models"]]
    except (OSError, ValueError, KeyError):
        return None
    return [n for n in names if "embed" not in n]


def warm_up(model: str) -> None:
    """Carrega o modelo na memória em segundo plano: a primeira pergunta não paga essa espera."""
    body = json.dumps({"model": model, "keep_alive": "30m"}).encode()

    def load() -> None:
        try:
            urllib.request.urlopen(urllib.request.Request(f"{OLLAMA}/api/generate", data=body), timeout=300).close()
        except OSError:
            pass  # sem Ollama o aviso já saiu; o chat mostra o erro

    Thread(target=load, daemon=True).start()


def env_text(token: str, model: str) -> str:
    return (
        f"KWISATZ_AUTH_TOKEN={token}\n"
        "DATABASE_URL=sqlite:///kwisatz.db\n"
        f"LLM_BASE_URL={OLLAMA}/v1\n"
        "LLM_API_KEY=ollama\n"  # o Ollama ignora, mas o adaptador exige um valor
        f"LLM_MODEL={model}\n"
        "LLM_TIMEOUT_SECONDS=300\n"
    )


def lan_ip() -> str:
    """IP deste PC na rede local (o connect em UDP não envia nada)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        try:
            sock.connect(("192.0.2.1", 80))
            return sock.getsockname()[0]
        except OSError:
            return "IP-DO-PC (veja com ipconfig)"


def bind_host(celular: bool, token: str) -> str:
    """Só abre para a rede com um token que não seja fraco nem o de exemplo."""
    if not celular:
        return "127.0.0.1"
    if len(token) < 12 or token.startswith("troque-"):
        raise SystemExit("Token fraco: troque KWISATZ_AUTH_TOKEN no .env (12+ caracteres) antes de abrir na rede.")
    return "0.0.0.0"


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
        env.write_text(env_text(secrets.token_urlsafe(12), (models or [default_model(ram_gb())])[0]), encoding="utf-8")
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
        else:
            warm_up(model)

    celular = "--celular" in sys.argv
    host = bind_host(celular, config.get("KWISATZ_AUTH_TOKEN", ""))

    subprocess.check_call([VENV_PYTHON, "-m", "alembic", "upgrade", "head"])
    worker = subprocess.Popen([VENV_PYTHON, "-m", "app.worker"])
    url = f"http://localhost:{PORT}"
    print(f"\nKWISATZ em {url}\nToken: {config.get('KWISATZ_AUTH_TOKEN', '')}\nPara parar: Ctrl+C\n")
    if celular:
        print(f"No celular (mesmo Wi-Fi): http://{lan_ip()}:{PORT}")
        print("Use só em rede de casa: a conexão não é criptografada.\n")
    Timer(2, webbrowser.open, [url]).start()
    try:
        subprocess.call([VENV_PYTHON, "-m", "uvicorn", "app.main:app", "--host", host, "--port", str(PORT)])
    except KeyboardInterrupt:
        pass
    finally:
        worker.terminate()


if __name__ == "__main__":
    main()
