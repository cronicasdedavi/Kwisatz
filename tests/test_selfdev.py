"""Autoprogramação: limites, aplicação só com testes verdes, backup, rollback e fluxo pela API."""

import asyncio
import json

import pytest

from app import selfdev
from app.adapters.llm import LLMResponse

EDIT = {"arquivo": "app/calc.py", "antigo": "return 1", "novo": "return 2"}


@pytest.fixture()
def project(tmp_path):
    root = tmp_path / "projeto"
    (root / "app").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "app/__init__.py").write_text("")
    (root / "app/calc.py").write_text("def f():\n    return 1\n")
    (root / "tests/test_calc.py").write_text("from app.calc import f\n\ndef test_f():\n    assert f() > 0\n")
    return root


@pytest.mark.parametrize("name", ["app/auth.py", "app/selfdev.py", "../fora.py", ".env", "app/../.env",
                                  "desktop.py", "tests/conftest.py"])
def test_protected_and_outside_files_are_refused(project, name):
    with pytest.raises(selfdev.SelfDevError):
        selfdev.build_change([{"arquivo": name, "antigo": "", "novo": "x = 1\n"}], project)


def test_existing_tests_cannot_be_weakened_and_syntax_is_checked(project):
    for edit in ({"arquivo": "tests/test_calc.py", "antigo": "> 0", "novo": "!= 99"},
                 {**EDIT, "novo": "return ("}):
        with pytest.raises(selfdev.SelfDevError):
            selfdev.build_change([edit], project)


def test_invisible_characters_are_refused(project):
    with pytest.raises(selfdev.SelfDevError, match="invisível"):
        selfdev.build_change([{**EDIT, "novo": "return 2  # \u202e"}], project)


def test_apply_then_rollback(project):
    message = selfdev.apply_change(selfdev.build_change([EDIT], project), "t1", project)
    assert "1 → 1" in message and "return 2" in (project / "app/calc.py").read_text()
    selfdev.rollback("t1", project)
    assert "return 1" in (project / "app/calc.py").read_text()


def test_failing_tests_leave_code_untouched(project):
    change = selfdev.build_change([{**EDIT, "novo": "return -1"}], project)
    with pytest.raises(selfdev.SelfDevError, match="nada foi alterado"):
        selfdev.apply_change(change, "t2", project)
    assert "return 1" in (project / "app/calc.py").read_text()
    assert not (project / selfdev.BACKUPS).exists()


def test_rollback_keeps_later_edits(project):
    selfdev.apply_change(selfdev.build_change([EDIT], project), "t3", project)
    (project / "app/calc.py").write_text("def f():\n    return 3\n")
    with pytest.raises(selfdev.SelfDevError, match="depois"):
        selfdev.rollback("t3", project)


def test_tests_run_without_secrets(project, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "segredo")
    (project / "tests/test_env.py").write_text(
        "import os\n\ndef test_env():\n    assert 'GEMINI_API_KEY' not in os.environ\n")
    assert selfdev.run_tests(project)[0]


def test_flow_needs_opt_in_and_approval(isolated_db, client, auth_headers, project, monkeypatch):
    from app import worker

    class Model:
        async def chat(self, messages, model=None):
            return LLMResponse(content=json.dumps({"resumo": "ok", "edicoes": [EDIT]}), model="m", duration_ms=1)

    monkeypatch.setattr(worker, "get_model_adapter", lambda **_k: Model())
    monkeypatch.setattr(selfdev, "ROOT", project)
    for fn in (selfdev.build_change, selfdev.apply_change, selfdev.rollback):
        monkeypatch.setattr(fn, "__defaults__", tuple(project if isinstance(d, type(project)) else d
                                                      for d in fn.__defaults__))

    def run():
        with isolated_db() as db:
            asyncio.run(worker.run_once(db))

    def create():
        return client.post("/api/v1/tasks", headers=auth_headers, json={
            "type": "codigo", "title": "t", "payload": {"goal": "mude app/calc.py"}}).json()["id"]

    def get(task_id):
        return client.get(f"/api/v1/tasks/{task_id}", headers=auth_headers).json()

    monkeypatch.delenv("KWISATZ_SELFDEV", raising=False)
    off = create()
    run()
    assert "desligada" in get(off)["error"]
    client.post(f"/api/v1/tasks/{off}/cancel", headers=auth_headers)

    monkeypatch.setenv("KWISATZ_SELFDEV", "1")
    task_id = create()
    run()
    assert get(task_id)["status"] == "waiting_approval"
    assert "return 1" in (project / "app/calc.py").read_text()  # nada muda antes de aprovar
    client.post(f"/api/v1/tasks/{task_id}/approve", headers=auth_headers)
    run()
    assert get(task_id)["status"] == "completed", get(task_id)["error"]
    assert "return 2" in (project / "app/calc.py").read_text()
    assert client.post(f"/api/v1/tasks/{task_id}/rollback", headers=auth_headers).status_code == 200
    assert "return 1" in (project / "app/calc.py").read_text()
