from __future__ import annotations

import asyncio

from app.tools import calculations


def test_finds_real_sums_and_ignores_dates_ranges_and_versions():
    assert calculations("Calcule 1234 * 5678 e salve") == [("1234 * 5678", "7006652")]
    assert calculations("2,5 + 1 x 4") == [("2,5 + 1 x 4", "6,5")]
    for text in ("hoje é 22/12/2026", "páginas 10-20", "versão 1.2.3", "(2+3)*4", "10% + 5", "1.200 + 3",
                 "Python 3.14", "call 21 98888-7777"):
        assert calculations(text) == [], text


def test_pure_sum_is_answered_without_model(client, auth_headers):
    conv = client.post("/api/v1/conversations", json={}, headers=auth_headers).json()["id"]
    reply = client.post(f"/api/v1/conversations/{conv}/messages", json={"content": "Quanto é 1234*5678?"},
                        headers=auth_headers).json()["assistant_message"]
    assert reply["content"] == "1234*5678 = 7006652" and reply["model"] == "kwisatz-calculadora"


def test_agent_rejects_wrong_arithmetic_even_if_reviewer_approves(isolated_db):
    from app import agent
    from app.models import Task

    class Model:
        answer = "O resultado é 7053352."

        async def chat(self, messages, model=None):
            from app.adapters.llm import LLMResponse

            system = messages[0]["content"]
            text = ('{"passos":[{"ferramenta":"raciocinar","entrada":"x"}]}' if system.startswith("Planeje")
                    else '{"ok":true}' if "revisor" in system else self.answer)
            return LLMResponse(content=text, model="m", duration_ms=1)

    for answer, expected in (("O resultado é 7053352.", False), ("O resultado é 7.006.652.", True)):
        Model.answer = answer
        with isolated_db() as db:
            task = Task(type="agent", title="t", payload_json={"goal": "Calcule 1234 * 5678"})
            db.add(task)
            db.commit()
            assert asyncio.run(agent.run_agent(db, task, Model()))[0] is expected
