"""Separate persistent background worker for KWISATZ tasks."""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import quote
import httpx
from sqlalchemy import and_, or_, select, update
from sqlalchemy.orm import Session

from app import selfdev
from app.adapters.llm import ModelAdapterError, get_model_adapter
from app.agent import Interrupted, run_agent, run_evolve
from app.config import get_settings
from app.db import SessionLocal
from app.models import ExecutionLog, Task, utcnow

RETRY_DELAY_SECONDS = 30
HEARTBEAT_SECONDS = 20
STALE_SECONDS = 90  # sem sinal por esse tempo, o dono da tarefa morreu
logger = logging.getLogger("kwisatz.worker")
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")


def claim_next_task(db: Session) -> Task | None:
    """Atomically claim one queued task using SKIP LOCKED on PostgreSQL."""
    # tarefa que já falhou espera um pouco antes da nova tentativa
    cutoff = utcnow() - timedelta(seconds=RETRY_DELAY_SECONDS)
    stmt = (
        select(Task)
        .where(Task.status == "queued", or_(Task.error.is_(None), Task.updated_at < cutoff))
        .order_by(Task.created_at.asc())
        .limit(1)
    )
    if db.bind and db.bind.dialect.name == "postgresql":
        stmt = stmt.with_for_update(skip_locked=True)

    task = db.scalar(stmt)
    if not task:
        return None

    # troca condicional: o SQLite não tem SKIP LOCKED, e dois workers leriam a mesma tarefa
    claimed = db.execute(
        update(Task).where(Task.id == task.id, Task.status == "queued")
        .values(status="running", attempts=Task.attempts + 1,
                started_at=task.started_at or utcnow(), updated_at=utcnow()),
        execution_options={"synchronize_session": False},
    ).rowcount
    db.commit()
    if not claimed:
        return None
    db.refresh(task)
    return task


async def fetch_wikipedia_summary(topic: str) -> dict:
    """Fetch a lightweight factual summary from Wikipedia REST API."""
    headers = {"User-Agent": "KWISATZ/0.1 (personal-ai-agent)"}
    async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
        for lang in ("pt", "en"):
            # busca primeiro: o tema digitado raramente é o título exato do artigo
            search = await client.get(
                f"https://{lang}.wikipedia.org/w/api.php",
                params={"action": "query", "list": "search", "srsearch": topic, "srlimit": 1, "format": "json"},
                headers=headers,
            )
            hits = search.json().get("query", {}).get("search", []) if search.status_code == 200 else []
            if not hits:
                continue
            encoded = quote(hits[0]["title"].replace(" ", "_"), safe="")
            url = f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/{encoded}"
            resp = await client.get(url, headers=headers)
            if resp.status_code == 200:
                data = resp.json()
                extract = (data.get("extract") or "").strip()
                if extract:
                    return {
                        "source_url": data.get("content_urls", {}).get("desktop", {}).get("page", url),
                        "title": data.get("title", topic),
                        "extract": extract,
                        "lang": lang,
                        "fetched_at": datetime.now(timezone.utc).isoformat(),
                    }
    return {
        "source_url": None,
        "title": topic,
        "extract": "",
        "lang": None,
        "fetched_at": datetime.now(timezone.utc).isoformat(),
    }


def _is_interrupted(db: Session, task_id: str) -> str | None:
    """Return 'paused' or 'cancelled' if task was interrupted externally."""
    db.expire_all()
    fresh = db.get(Task, task_id)
    if fresh and fresh.status in ("paused", "cancelled"):
        return fresh.status
    return None


def _still_running(db: Session, task_id: str) -> bool:
    """Trava a linha (ou o banco, no SQLite) até o commit, só se a tarefa ainda está em execução."""
    return bool(db.execute(
        update(Task).where(Task.id == task_id, Task.status == "running").values(updated_at=utcnow()),
        execution_options={"synchronize_session": False},
    ).rowcount)


async def execute_task(db: Session, task: Task) -> None:
    started = time.perf_counter()
    model_used: str | None = None
    cost_usd: float | None = None
    verified = False

    try:
        if task.type == "research_topic":
            topic = str(task.payload_json.get("topic") or task.title).strip()
            wiki = await fetch_wikipedia_summary(topic)

            interrupted = _is_interrupted(db, task.id)
            if interrupted:
                logger.info("Task %s interrompida (%s) após coleta.", task.id, interrupted)
                return

            settings = get_settings()
            summary_text = ""
            if (settings.llm_api_key or settings.extra_providers) and wiki["extract"]:
                try:
                    adapter = get_model_adapter(settings)
                    llm_resp = await adapter.chat(
                        [
                            {
                                "role": "system",
                                "content": (
                                    "Resuma o texto abaixo em português separando: "
                                    "1) Fatos verificados, 2) Lacunas/incertezas, 3) Fonte e data."
                                ),
                            },
                            {
                                "role": "user",
                                "content": (
                                    f"Tema: {topic}\nFonte: {wiki['source_url']}\n"
                                    f"Data: {wiki['fetched_at']}\n\nTexto:\n{wiki['extract']}"
                                ),
                            },
                        ]
                    )
                    summary_text = llm_resp.content
                    model_used = llm_resp.model
                    cost_usd = llm_resp.cost_usd
                    verified = True
                except ModelAdapterError as exc:
                    summary_text = (
                        f"Fato (Wikipedia {wiki['lang']}): {wiki['extract']}\n"
                        f"Observação: resumo por modelo indisponível ({exc})."
                    )
                    verified = bool(wiki["extract"])
            elif wiki["extract"]:
                summary_text = f"Fato (Wikipedia {wiki['lang']}): {wiki['extract']}"
                verified = True
            else:
                summary_text = (
                    f"Nenhum artigo encontrado na Wikipedia para '{topic}'. "
                    "Tente um termo mais específico."
                )
                verified = False

            interrupted = _is_interrupted(db, task.id)
            if interrupted:
                logger.info("Task %s interrompida (%s) antes de finalizar.", task.id, interrupted)
                return

            task.status = "completed"
            task.result_json = {
                "topic": topic,
                "summary": summary_text,
                "source_url": wiki["source_url"],
                "fetched_at": wiki["fetched_at"],
            }
            task.finished_at = utcnow()
            task.updated_at = utcnow()
        elif task.type == "agent":
            verified, reason = await run_agent(db, task, get_model_adapter(complex_task=True))
            # resultado reprovado não é declarado concluído
            task.status = "completed" if verified else "failed"
            task.error = None if verified else f"Reprovado na verificação: {reason}"
            task.finished_at = utcnow()
            task.updated_at = utcnow()
        elif task.type == "evolve":
            await run_evolve(db, task, get_model_adapter(complex_task=True))
            task.status = "waiting_approval"
            task.error = None
            task.updated_at = utcnow()
            verified = False
        elif task.type == "codigo":
            state = task.result_json or {}
            if not state.get("approved"):
                await selfdev.propose(db, task, get_model_adapter(complex_task=True))
                task.status = "waiting_approval"
            else:  # o usuário já leu o diff: testar e aplicar, sem novas tentativas automáticas
                try:
                    selfdev.check_enabled()
                    # em outra thread: os testes levam minutos e travariam o loop
                    report = await asyncio.to_thread(selfdev.apply_change, state, task.id)
                    task.status, task.error, verified = "completed", None, True
                    task.result_json = {**state, "backup": task.id, "summary":
                                        f"Aplicado. {report} Reinicie o KWISATZ para valer.\n\n{state['diff']}"}
                except selfdev.SelfDevError as exc:
                    task.status, task.error = "failed", str(exc)
                task.finished_at = utcnow()
            task.updated_at = utcnow()
        else:
            raise ValueError(f"Tipo de tarefa não suportado: {task.type}")

        # pausa/cancelamento que chegou no fim vale (código já aplicado continua "completed")
        applied = task.type == "codigo" and (task.result_json or {}).get("backup")
        if not _still_running(db, task.id) and not applied:
            db.rollback()
            return

        duration_ms = int((time.perf_counter() - started) * 1000)
        db.add(
            ExecutionLog(
                task_id=task.id,
                action=f"task_execute:{task.type}",
                model=model_used,
                duration_ms=duration_ms,
                cost_usd=cost_usd,
                status=task.status,
                attempts=task.attempts,
                verified=verified,
                details_json={"source_url": (task.result_json or {}).get("source_url")},
            )
        )
        db.commit()
    except Interrupted:
        logger.info("Task %s interrompida pelo usuário.", task.id)
    except Exception as exc:
        db.rollback()  # se o erro veio do banco, a sessão precisa disso para registrar a falha
        if not _still_running(db, task.id):  # não desfazer pausa/cancelamento
            db.rollback()
            return
        duration_ms = int((time.perf_counter() - started) * 1000)
        task.error = str(exc)
        task.status = "queued" if task.attempts < task.max_attempts else "failed"
        if task.status == "failed":
            task.finished_at = utcnow()
        task.updated_at = utcnow()
        db.add(
            ExecutionLog(
                task_id=task.id,
                action=f"task_execute:{task.type}",
                model=model_used,
                duration_ms=duration_ms,
                status=task.status,
                error=str(exc),
                attempts=task.attempts,
                verified=False,
            )
        )
        db.commit()


def requeue_orphaned_tasks(db: Session) -> None:
    """Devolve à fila tarefas 'running' cujo worker parou de dar sinal."""
    # quem já esgotou as tentativas não volta: pode ser a causa da queda
    running = and_(Task.status == "running", Task.updated_at < utcnow() - timedelta(seconds=STALE_SECONDS))
    db.execute(update(Task).execution_options(synchronize_session=False).where(running, Task.attempts >= Task.max_attempts)
               .values(status="failed", error="Interrompida repetidas vezes."))
    db.execute(update(Task).execution_options(synchronize_session=False).where(running).values(status="queued"))
    db.commit()
    db.expire_all()  # quem já tinha a tarefa carregada relê o estado novo


def schedule_evolution(db: Session, hours: float) -> bool:
    """Cria um ciclo de evolução quando passou o intervalo e não há proposta pendente."""
    if hours <= 0:
        return False
    recent = db.scalar(select(Task.id).where(
        Task.type == "evolve",
        or_(Task.created_at > utcnow() - timedelta(hours=hours),
            Task.status.in_(("queued", "running", "waiting_approval", "paused"))),
    ).limit(1))
    if recent:
        return False
    db.add(Task(type="evolve", title="Ciclo de evolução automático", payload_json={}))
    db.commit()
    return True


async def _heartbeat(task_id: str) -> None:
    while True:
        await asyncio.sleep(HEARTBEAT_SECONDS)
        try:
            with SessionLocal() as db:
                _still_running(db, task_id)  # renova updated_at
                db.commit()
        except Exception:
            logger.exception("Falha no heartbeat da tarefa %s", task_id)


async def run_once(db: Session) -> bool:
    task = claim_next_task(db)
    if not task:
        return False
    logger.info("Executando tarefa %s (%s)", task.id, task.title)
    beat = asyncio.create_task(_heartbeat(task.id))
    try:
        await execute_task(db, task)
    finally:
        beat.cancel()
    return True


async def worker_loop() -> None:
    poll = get_settings().worker_poll_interval
    logger.info("KWISATZ worker iniciado (intervalo=%.1fs)", poll)
    while True:
        try:
            with SessionLocal() as db:
                requeue_orphaned_tasks(db)
                schedule_evolution(db, get_settings().evolve_hours)
                did_work = await run_once(db)
        except Exception:  # ex.: banco ocupado; o worker não pode morrer em silêncio
            logger.exception("Falha no worker; tentando de novo.")
            did_work = False
        if not did_work:
            await asyncio.sleep(poll)


if __name__ == "__main__":
    asyncio.run(worker_loop())
