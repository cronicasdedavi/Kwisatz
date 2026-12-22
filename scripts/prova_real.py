"""Prova de ponta a ponta contra um servidor KWISATZ e um modelo reais.

Uso: python scripts/prova_real.py URL TOKEN
"""

import sys
import time

import httpx

api = httpx.Client(base_url=sys.argv[1] + "/api/v1", headers={"Authorization": f"Bearer {sys.argv[2]}"}, timeout=600)


def post(path, **body):
    resp = api.post(path, json=body)
    resp.raise_for_status()
    return resp.json()


def wait(task_id):
    for _ in range(360):
        task = api.get(f"/tasks/{task_id}").json()
        if task["status"] in ("completed", "failed", "waiting_approval"):
            return task
        time.sleep(5)
    raise SystemExit("tarefa não terminou em 30 minutos")


conv = post("/conversations", title="prova")["id"]
post(f"/conversations/{conv}/messages", content="/lembrar Meu projeto se chama KWISATZ e é escrito em Python.")
other = post("/conversations")["id"]
answer = post(f"/conversations/{other}/messages", content="Em que linguagem meu projeto é escrito?")
reply = answer["assistant_message"]["content"]
print("CHAT:", reply[:300])
assert "python" in reply.lower(), "o modelo não usou a memória"

# tempo de resposta: quando aparece o primeiro texto e quando termina
for attempt in (1, 2):
    started, first = time.time(), None
    with api.stream("POST", f"/conversations/{other}/stream", json={"content": "Diga olá em uma frase."}) as resp:
        resp.raise_for_status()
        for line in resp.iter_lines():
            assert '"error"' not in line, line
            first = first or time.time() - started
    print(f"TEMPO pergunta {attempt}: primeiro texto em {first:.1f}s, completa em {time.time() - started:.1f}s")

CALC = {"goal": "Calcule 1234 * 5678 e depois crie o arquivo conta.txt com o resultado"}
for kind, payload in (("agent", {"goal": "Explique o que é fotossíntese"}), ("agent", CALC), ("evolve", {})):
    started = time.time()
    task = wait(post("/tasks", type=kind, title=kind, payload=payload)["id"])
    result = task["result_json"] or {}
    print(f"\n== {kind}: {task['status']} em {time.time() - started:.0f}s; erro: {task['error']}")
    print("plano:", [s["tool"] for s in result.get("plan", [])], "| plano padrão:", result.get("default_plan"))
    print("fontes:", result.get("sources", [])[:4])
    print(str(result.get("summary", ""))[:1500])
    print("passos:", [(d["tool"], d["output"][:80]) for d in result.get("done", [])])
    print("arquivos:", list(result.get("files", {})))
    assert result.get("summary"), f"{kind} não produziu resultado"

print("\nMODELOS:", api.get("/models").json()["stats"])
