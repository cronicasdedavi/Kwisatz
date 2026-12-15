# KWISATZ — Sessão 1 (Fatia Vertical)

Núcleo **FastAPI + PostgreSQL + Worker separado + PWA instalável**, independente de fornecedor de modelo (compatível com OpenAI / OmniRoute).

## Windows: aplicativo pronto (mais fácil)

1. Instale o [Ollama](https://ollama.com) e rode `ollama pull qwen2.5:3b`.
2. Baixe o [KWISATZ.exe](https://github.com/cronicasdedavi/Kwisatz/releases/latest/download/KWISATZ.exe) e dê dois cliques.

O programa não é assinado: se o Windows avisar, clique em **Mais informações > Executar assim mesmo**.
Conversas e configuração ficam em `%LOCALAPPDATA%\KWISATZ` e sobrevivem a atualizações.
Para mudar o uso no celular, edite `KWISATZ_CELULAR` (1 ou 0) no `.env` dessa pasta.

## Agente, modelos e evolução

- **Tarefas > Agente:** planeja e executa passos (pesquisa na Wikipedia, Hacker News e GitHub, leitura de páginas, cálculo, memória e criação de arquivos para baixar), responde e revisa a própria resposta. Se reprovar, planeja os passos que faltam uma vez. Ele não executa código nem comandos. Se a revisão reprovar, a tarefa fica como `failed`, com o motivo. A revisão é feita por um modelo e pode errar.
- **Tarefas > Evolução:** analisa falhas, pesquisa e **propõe** melhorias. Nada é aplicado sem você aprovar. Só regras de estratégia são aplicadas (viram memória, que você pode excluir); o programa **não altera o próprio código**.
- **Modelos:** o principal é o do `.env`; veja os provedores extras em `.env.example` (copie as linhas para `%LOCALAPPDATA%\\KWISATZ\\.env`). Modelos que falharam há pouco vão para o fim da fila.
- **Limites:** memória por palavras-chave, e também por significado se `KWISATZ_EMBED_MODEL` estiver definido (no Ollama: `ollama pull nomic-embed-text`); chaves ficam em texto no `.env`; acesso pela rede sem HTTPS.

## Windows, pelo código-fonte

1. Instale o [Python](https://www.python.org/downloads/) (3.12 ou mais novo, marque "Add to PATH") e o [Ollama](https://ollama.com).
2. Baixe um modelo: `ollama pull qwen2.5:7b` (PC fraco: `ollama pull qwen2.5:3b`).
3. Dê dois cliques em `iniciar.bat` (Linux/macOS: `python3 start.py`).
4. Cole no navegador o token mostrado na janela e clique em **Conectar**.

Os dados ficam em `kwisatz.db` e a configuração em `.env`. Para trocar de modelo, edite `LLM_MODEL` no `.env` e reinicie.
Achou um erro? Copie o texto da janela preta e anote o que você fez antes dele aparecer.

## Usar no celular (Android, mesmo Wi-Fi)

1. No PC, abra `iniciar-celular.bat`. Se o Windows perguntar, permita o acesso apenas em **redes privadas**.
2. No Chrome do celular, digite o endereço `http://...:8000` mostrado na janela e o token (fica salvo).
3. Opcional: menu do Chrome > **Adicionar à tela inicial**.

O PC precisa ficar ligado. A conexão é HTTP sem criptografia: não use em Wi-Fi público nem abra a porta no roteador.
Se não conectar, confira se a rede do Windows está como "Privada".

## Com Docker (PostgreSQL)

```bash
cp .env.example .env
# Edite .env com KWISATZ_AUTH_TOKEN e LLM_API_KEY (e LLM_BASE_URL/LLM_MODEL se usar OmniRoute)
docker compose up --build
```

Acesse `http://localhost:8000`, informe o `KWISATZ_AUTH_TOKEN` e instale a PWA pelo navegador (Android/Desktop).

## Backup e restauração

```bash
# Gerar backup compactado
docker compose exec api python -m app.backup backups/snapshot.json.gz

# Restaurar backup
docker compose exec api python -m app.restore backups/snapshot.json.gz
```

## Testes

```bash
pytest
```

## Hospedagem recomendada (custo zero / baixo)

- **Opção recomendada (R$ 0/mês para começar):** **Neon** (PostgreSQL gratuito: 0,5 GB, sempre disponível) + **Render** (Web Service gratuito com HTTPS automático para a API/PWA) + **Koyeb** ou **Fly.io** (worker separado gratuito/baixo custo) — ou **Railway** (~US$ 5/mês) para rodar `api` + `worker` + `postgres` juntos via `docker-compose`.
- **Prós:** HTTPS automático (obrigatório para PWA no Android), zero manutenção de servidor, deploy direto do GitHub.
- **Contras e limites:** Planos gratuitos como o Render Web Service entram em *sleep* após 15 min sem tráfego (latência de ~30s ao acordar); um worker contínuo no plano gratuito do Koyeb/Fly tem limite mensal de horas/RAM (256–512 MB), mas suficiente para o monólito leve em Python.
