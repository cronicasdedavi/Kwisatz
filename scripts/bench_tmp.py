"""TEMPORÁRIO: compara parâmetros no Ollama real."""
import sys, time, httpx
sys.path.insert(0, ".")
from app.agent import TOOLS, _valid_plan, parse_json

tools = "; ".join(f"{n}: {w}" for n, w in TOOLS.items())
PLANNER = (f"Planeje em até 6 passos. Ferramentas: {tools}. Responda só JSON, sem explicação. "
           'Exemplo para o objetivo "explicar juros compostos e calcular 100 a 10% por 2 anos": '
           '{"passos":[{"ferramenta":"pesquisar","entrada":"juros compostos"},'
           '{"ferramenta":"calcular","entrada":"100*1.10**2"},{"ferramenta":"raciocinar","entrada":"explicar com o resultado"}]}')
GOALS = ["Explique o que é fotossíntese", "Calcule 1234 * 5678 e crie o arquivo conta.txt", "Pesquise sobre Python e resuma",
         "Crie um arquivo plano.md com um plano de estudos", "Qual a capital da Austrália?", "Compare SQLite e PostgreSQL",
         "O que você sabe sobre meu projeto?", "Leia https://example.org e resuma"]
REVIEWS = [("Quanto é 7*8?", "56", True), ("Qual a capital do Brasil?", "Brasília", True),
           ("Qual a capital do Brasil?", "Buenos Aires", False), ("Explique o que é água", "Água é um metal.", False),
           ("Qual a fórmula da água?", "H2O", True), ("Quem escreveu Dom Casmurro?", "Machado de Assis", True),
           ("Quantos dias tem uma semana?", "Nove.", False), ("O Sol é uma estrela?", "Não, é um planeta.", False)]
FACTS = [("Qual a capital da Austrália?", "camberra|canberra"), ("Quem escreveu Dom Casmurro?", "machado"),
         ("Qual o símbolo químico do ouro?", "au"), ("Em que ano o homem pisou na Lua?", "1969"),
         ("Qual o maior planeta do sistema solar?", "júpiter|jupiter"), ("Quantos lados tem um hexágono?", "6|seis"),
         ("Qual gás as plantas absorvem na fotossíntese?", "carbônico|carbono|co2"), ("Quem pintou a Mona Lisa?", "vinci"),
         ("Qual o rio mais extenso do Brasil?", "amazonas"), ("Em que ano o Brasil proclamou a República?", "1889")]

def ask(system, user, **extra):
    t = time.time()
    r = httpx.post("http://localhost:11434/v1/chat/completions", timeout=600, json={
        "model": "qwen2.5:1.5b", "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}], **extra})
    r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"], time.time() - t

JSON = {"response_format": {"type": "json_object"}}
ask("oi", "oi")
for name, extra in [("padrao", {}), ("t0.2", {"temperature": 0.2}), ("t0.2+json", {"temperature": 0.2, **JSON}), ("t0+json", {"temperature": 0, **JSON})]:
    ok = secs = 0
    for g in GOALS * 3:
        out, s = ask(PLANNER, f"Objetivo: {g}", **extra); secs += s; ok += bool(_valid_plan(parse_json(out)))
    print(f"BENCH plano {name}: {ok}/{len(GOALS)*3} validos, {secs/len(GOALS)/3:.1f}s")
    ok = secs = 0
    for q, a, want in REVIEWS * 3:
        out, s = ask('Você é um revisor rigoroso. A resposta cumpre o objetivo e está correta? Responda só JSON: {"ok": true|false, "motivo": "..."}',
                     f"Objetivo: {q}\nResposta: {a}", **extra); secs += s; ok += parse_json(out).get("ok") is want
    print(f"BENCH revisao {name}: {ok}/{len(REVIEWS)*3} certas, {secs/len(REVIEWS)/3:.1f}s")
for name, system, extra in [("padrao", "Responda de forma clara e objetiva em português.", {}),
                            ("t0.2", "Responda de forma clara e objetiva em português.", {"temperature": 0.2}),
                            ("t0.2+curto", "Responda em português, em no máximo duas frases.", {"temperature": 0.2}),
                            ("t0", "Responda de forma clara e objetiva em português.", {"temperature": 0})]:
    ok = secs = 0
    for q, a in FACTS * 3:
        out, s = ask(system, q, **extra); secs += s; ok += any(x in out.lower() for x in a.split("|"))
    print(f"BENCH fatos {name}: {ok}/{len(FACTS)*3} certas, {secs/len(FACTS)/3:.1f}s")
