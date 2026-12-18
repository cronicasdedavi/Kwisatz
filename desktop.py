"""Ponto de entrada do KWISATZ.exe: servidor, worker e janela num processo só."""

from __future__ import annotations

import asyncio
import os
import secrets
import subprocess
import sys
import threading
import urllib.request
import webbrowser
from pathlib import Path

from dotenv import load_dotenv

import start

BUNDLE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
# fora da pasta do .exe: atualizar o programa não apaga conversas nem configuração
HOME = Path(os.getenv("KWISATZ_HOME") or Path(os.getenv("LOCALAPPDATA", Path.home())) / "KWISATZ")
URL = f"http://localhost:{start.PORT}"


def prepare(home: Path) -> str:
    """Cria a configuração na primeira execução e devolve o token."""
    home.mkdir(parents=True, exist_ok=True)
    env = home / ".env"
    if not env.exists():
        models = start.ollama_models()
        try:
            phone = input("Usar também no celular (mesmo Wi-Fi)? [s/N] ").strip().lower() == "s"
        except EOFError:
            phone = False
        text = start.env_text(secrets.token_urlsafe(12), (models or [start.default_model(start.ram_gb())])[0])
        env.write_text(f"{text}KWISATZ_CELULAR={int(phone)}\n", encoding="utf-8")
    load_dotenv(env, override=True, encoding="utf-8-sig")
    os.environ["DATABASE_URL"] = f"sqlite:///{(home / 'kwisatz.db').as_posix()}"
    return os.environ.get("KWISATZ_AUTH_TOKEN", "")


def open_window(token: str) -> None:
    """Abre em janela de aplicativo (Edge); sem Edge, usa o navegador padrão."""
    if os.getenv("KWISATZ_SEM_JANELA"):
        return
    url = f"{URL}/#token={token}"  # o trecho após # não é enviado ao servidor
    for var in ("ProgramFiles(x86)", "ProgramFiles"):
        edge = Path(os.getenv(var, "")) / "Microsoft/Edge/Application/msedge.exe"
        if os.getenv(var) and edge.exists():
            subprocess.Popen([edge, f"--app={url}"])
            return
    webbrowser.open(url)


def already_running() -> bool:
    try:
        with urllib.request.urlopen(f"{URL}/health", timeout=2) as resp:
            return resp.status == 200
    except OSError:
        return False


def main() -> None:
    token = prepare(HOME)
    if already_running():
        open_window(token)
        return

    phone = os.getenv("KWISATZ_CELULAR") == "1"
    host = start.bind_host(phone, token)
    models = start.ollama_models()
    model = os.getenv("LLM_MODEL", "")
    if os.getenv("LLM_BASE_URL", "").startswith(start.OLLAMA):
        if models is None:
            print("AVISO: Ollama não respondeu. Instale em https://ollama.com e deixe-o aberto.")
        elif model not in models and f"{model}:latest" not in models:
            print(f"AVISO: modelo ausente. Rode:  ollama pull {model}")
        else:
            start.warm_up(model)

    # importados só aqui: o banco é configurado pelas variáveis definidas acima
    import uvicorn
    from alembic import command
    from alembic.config import Config

    from app.main import app
    from app.worker import worker_loop

    cfg = Config()
    migrations = BUNDLE / ("migrations" if getattr(sys, "frozen", False) else "alembic")
    cfg.set_main_option("script_location", str(migrations))
    command.upgrade(cfg, "head")

    threading.Thread(target=lambda: asyncio.run(worker_loop()), daemon=True).start()
    print(f"\nKWISATZ aberto em {URL}\nDados e configuração: {HOME}")
    if phone:
        print(f"Celular (mesmo Wi-Fi): http://{start.lan_ip()}:{start.PORT}\nToken: {token}")
    print("Feche esta janela para encerrar.\n")
    threading.Timer(1.5, open_window, [token]).start()
    uvicorn.run(app, host=host, port=start.PORT)


if __name__ == "__main__":
    try:
        main()
    except (Exception, SystemExit) as exc:
        if exc.__class__ is SystemExit and exc.code in (0, None):
            raise
        print(f"\nERRO: {exc!r}")
        if sys.stdin and sys.stdin.isatty():
            input("Copie a mensagem acima e aperte Enter para fechar.")
        raise
