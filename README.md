# KWISATZ — Sessão 1 (Fatia Vertical)

Núcleo **FastAPI + PostgreSQL + Worker separado + PWA instalável**, independente de fornecedor de modelo (compatível com OpenAI / OmniRoute).

## Configuração mínima e execução local (1 comando)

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
