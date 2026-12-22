"""Interface no navegador. Opcional: pip install playwright && python -m playwright install chromium."""

from __future__ import annotations

import socket
import threading
import time

import pytest
import uvicorn

from app import main as main_module

playwright = pytest.importorskip("playwright.sync_api")


@pytest.fixture()
def server(isolated_db):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    srv = uvicorn.Server(uvicorn.Config(main_module.app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not srv.started:
        assert time.monotonic() < deadline, "servidor não subiu"
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    srv.should_exit = True
    thread.join(timeout=10)


def test_pwa_connects_saves_memory_and_works_offline(server):
    with playwright.sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except playwright.Error as exc:
            pytest.skip(f"Chromium não instalado: {exc}")
        page = browser.new_page(viewport={"width": 390, "height": 844})  # celular
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: m.type == "error" and errors.append(m.text))

        page.goto(f"{server}/#token=test-secret-token")
        playwright.expect(page.locator("#ws-status")).to_have_text("conectado")
        assert "token" not in page.url

        page.click("[data-tab=memory]")
        page.fill("#memory-content", '<img src=x onerror=alert(1)> "aspas"')
        page.click("#memory-form button")
        playwright.expect(page.locator("#memories-list")).to_contain_text('<img src=x onerror=alert(1)> "aspas"')
        assert page.locator("#memories-list img").count() == 0

        page.click("[data-tab=tasks]")
        page.fill("#task-topic", "teste de tela")
        page.click("#task-form button")
        playwright.expect(page.locator("#tasks-list")).to_contain_text("queued")
        page.click("#tasks-list button:has-text('Pausar')")
        playwright.expect(page.locator("#tasks-list")).to_contain_text("paused")
        assert not errors, errors

        page.evaluate("navigator.serviceWorker.ready")
        page.reload()
        page.context.set_offline(True)
        page.reload()
        assert page.title() == "KWISATZ"
        browser.close()
