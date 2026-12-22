"""KWISATZ FastAPI core application (HTTP + WebSocket + static PWA)."""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from pathlib import Path
from fastapi import Depends, FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect, status
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import selfdev
from app.adapters.llm import ModelAdapterError, get_model_adapter, is_cooling
from app.agent import approve_proposals, log_failed_models, model_stats, today
from app.auth import require_auth, verify_token
from app.config import get_settings
from app.db import SessionLocal, get_db
from app.memory import (
    approved_strategies,
    format_memories_for_prompt,
    recall,
    retrieve_relevant_memories,
    save_memory,
)
from app.models import Conversation, ExecutionLog, Memory, Message, Task, utcnow
from app.tools import calculations
from app.schemas import (
    ChatExchangeOut,
    ConversationCreate,
    ConversationOut,
    ExecutionLogOut,
    MemoryCreate,
    MemoryOut,
    MemoryUpdate,
    MessageCreate,
    MessageOut,
    TaskCreate,
    TaskOut,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"
# shortcut: corte por nº de mensagens; trocar por contagem de tokens se o contexto ainda estourar.
HISTORY_LIMIT = 20
HISTORY_CHARS = 8000

app = FastAPI(title="KWISATZ Core", version="0.1.0")


# o token fica no localStorage: mesmo com um script injetado, nada sai para outro servidor.
# 'unsafe-inline' porque a interface usa onclick no HTML gerado.
_CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
        "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
_CSP += "; connect-src 'self'"


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    if request.url.path not in ("/docs", "/redoc"):  # essas carregam scripts de CDN
        response.headers["Content-Security-Policy"] = _CSP
    return response


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/v1/conversations", response_model=list[ConversationOut], dependencies=[Depends(require_auth)])
def list_conversations(db: Session = Depends(get_db)) -> list[Conversation]:
    return list(db.scalars(select(Conversation).order_by(Conversation.updated_at.desc())).all())


@app.post(
    "/api/v1/conversations",
    response_model=ConversationOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_auth)],
)
def create_conversation(body: ConversationCreate, db: Session = Depends(get_db)) -> Conversation:
    conv = Conversation(title=body.title)
    db.add(conv)
    db.commit()
    db.refresh(conv)
    return conv


@app.delete(
    "/api/v1/conversations/{conversation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_auth)],
)
def delete_conversation(conversation_id: str, db: Session = Depends(get_db)) -> Response:
    conv = db.get(Conversation, conversation_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversa não encontrada.")
    db.delete(conv)  # memórias e logs ficam, só perdem o vínculo
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@app.get(
    "/api/v1/conversations/{conversation_id}/messages",
    response_model=list[MessageOut],
    dependencies=[Depends(require_auth)],
)
def list_messages(conversation_id: str, db: Session = Depends(get_db)) -> list[Message]:
    conv = db.get(Conversation, conversation_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversa não encontrada.")
    return list(
        db.scalars(
            select(Message)
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.created_at.asc())
        ).all()
    )


def _save_reply(db: Session, conversation_id: str, content: str, model: str, **log) -> Message:
    message = Message(conversation_id=conversation_id, role="assistant", content=content, model=model)
    db.add(message)
    if conv := db.get(Conversation, conversation_id):
        conv.updated_at = utcnow()
    log["details_json"] = {**(log.get("details_json") or {}), "check": "non_empty"}  # sem revisão de conteúdo
    db.add(ExecutionLog(conversation_id=conversation_id, model=model, status="completed",
                        verified=bool(content.strip()), **log))
    db.commit()
    db.refresh(message)
    return message


def _record_failure(db: Session, conversation_id: str, user_id: str, model: str | None,
                    exc: ModelAdapterError) -> None:
    log_failed_models(db, exc.failed_models, conversation_id=conversation_id)
    # sem resposta, a pergunta sai do histórico: reenviar não a duplica (a tela devolve o texto)
    if message := db.get(Message, user_id):
        db.delete(message)
    db.add(ExecutionLog(conversation_id=conversation_id, action="chat_completion", model=model,
                        status="failed", error=str(exc), attempts=1, verified=False))
    db.commit()


def _store_question(db: Session, conversation_id: str, content: str):
    """Grava a pergunta. Devolve (pergunta, resposta pronta, histórico que cabe)."""
    conv = db.get(Conversation, conversation_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversa não encontrada.")

    if conv.title in ("Nova conversa", "Conversa inicial") and not content.startswith("/"):
        conv.title = " ".join(content.split())[:60] or conv.title

    user_msg = Message(conversation_id=conversation_id, role="user", content=content)
    db.add(user_msg)
    conv.updated_at = utcnow()
    db.commit()
    db.refresh(user_msg)

    if content.strip().lower().startswith("/lembrar "):
        fact = content.strip()[9:].strip()
        if fact:
            mem = save_memory(db, content=fact, kind="semantic",
                              source_conversation_id=conversation_id, importance=0.85)
            reply = _save_reply(db, conversation_id, f"Memória salva (id={mem.id[:8]}): {mem.content}",
                                "kwisatz-memory", action="memory_save", duration_ms=0, attempts=1,
                                details_json={"memory_id": mem.id})
            return user_msg, reply, []

    # pergunta que é só uma conta: responde na hora, sem modelo
    asked = re.sub(r"^\s*(quanto\s+(é|e)|calcule)\s+|\s*[?=.]*\s*$", "", content, flags=re.IGNORECASE)
    if (sums := calculations(asked)) and sums[0][0] == asked:
        reply = _save_reply(db, conversation_id, f"{asked} = {sums[0][1]}", "kwisatz-calculadora",
                            action="calculate", duration_ms=0, attempts=1)
        return user_msg, reply, []

    history = db.scalars(
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at.desc())
        .limit(HISTORY_LIMIT)
    ).all()
    # conversa longa pesa em modelo local: fica o que cabe, sempre com a pergunta atual
    kept, size = [], 0
    for message in history:
        size += len(message.content)
        if kept and size > HISTORY_CHARS:
            break
        kept.append(message)
    kept.reverse()
    return user_msg, None, kept


async def _prepare_chat(db: Session, conversation_id: str, content: str):
    """Devolve (pergunta, resposta pronta, prompt, nº de memórias)."""
    # o banco é síncrono: em thread, um disco lento ou um lock não param as outras requisições
    user_msg, ready, kept = await asyncio.to_thread(_store_question, db, conversation_id, content)
    if ready:
        return user_msg, ready, [], 0
    # a pergunta anterior entra na busca: "e quanto ele custa?" sozinho não diz o assunto
    asked = [m.content for m in kept if m.role == "user"][-2:]
    memories = await recall(db, "\n".join(asked), limit=5)
    system_prompt = (
        "Você é o KWISATZ, um agente de IA pessoal de longo prazo. "
        "Responda de forma clara, honesta e objetiva; a pergunta simples, em poucas frases. "
        f"Nunca invente fatos, execuções ou fontes. {today()}"
    )
    if strategies := await asyncio.to_thread(approved_strategies, db):
        system_prompt = f"{system_prompt}\n\nEstratégias aprovadas pelo usuário:\n{strategies}"
    prompt = [{"role": "system", "content": system_prompt},
              *[{"role": m.role, "content": m.content} for m in kept]]
    if sums := calculations(content):
        facts = "; ".join(f"{e} = {r}" for e, r in sums)
        prompt[-1]["content"] += f"\n\n(Calculado pelo sistema, use estes valores: {facts})"
    if block := format_memories_for_prompt(memories):
        # no fim, não no sistema: o modelo local reaproveita o começo que não mudou
        prompt[-1]["content"] = f"{block}\n\nMensagem do usuário:\n{prompt[-1]['content']}"
    return user_msg, None, prompt, len(memories)


def _exchange(user_msg: Message, reply: Message) -> ChatExchangeOut:
    return ChatExchangeOut(user_message=MessageOut.model_validate(user_msg),
                           assistant_message=MessageOut.model_validate(reply))


@app.post(
    "/api/v1/conversations/{conversation_id}/messages",
    response_model=ChatExchangeOut,
    dependencies=[Depends(require_auth)],
)
async def send_message(
    conversation_id: str,
    body: MessageCreate,
    db: Session = Depends(get_db),
) -> ChatExchangeOut:
    user_msg, ready, prompt, used = await _prepare_chat(db, conversation_id, body.content)
    if ready:
        return _exchange(user_msg, ready)
    try:
        adapter = get_model_adapter()  # LLM_PROVIDER errado vira 502 com motivo, não 500
        llm_resp = await adapter.chat(prompt, model=body.model)
    except ModelAdapterError as exc:
        await asyncio.to_thread(_record_failure, db, conversation_id, user_msg.id, body.model, exc)
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    await asyncio.to_thread(log_failed_models, db, llm_resp.failed_models, conversation_id=conversation_id)
    reply = await asyncio.to_thread(
        _save_reply, db, conversation_id, llm_resp.content, llm_resp.model, action="chat_completion",
        duration_ms=llm_resp.duration_ms, cost_usd=llm_resp.cost_usd, attempts=llm_resp.attempts,
        details_json={"usage": llm_resp.usage, "fallback_used": llm_resp.fallback_used, "memories_used": used},
    )
    return _exchange(user_msg, reply)


@app.post("/api/v1/conversations/{conversation_id}/stream", dependencies=[Depends(require_auth)])
async def stream_message(conversation_id: str, body: MessageCreate, db: Session = Depends(get_db)):
    """Igual a /messages, mas entrega o texto enquanto o modelo escreve (uma linha JSON por pedaço)."""
    user_msg, ready, prompt, used = await _prepare_chat(db, conversation_id, body.content)
    user_id = user_msg.id

    def line(**data) -> str:
        return json.dumps(data, ensure_ascii=False) + "\n"

    async def events():
        if ready:
            yield line(text=ready.content)
            return
        parts: list[str] = []
        info: dict = {}
        error = None
        started = time.perf_counter()
        first_ms = None
        # sessão própria: a da requisição é fechada antes de a resposta terminar de sair
        with SessionLocal() as own:
            try:
                adapter = get_model_adapter()
                async for piece in adapter.stream(prompt, info, model=body.model):
                    first_ms = first_ms or int((time.perf_counter() - started) * 1000)
                    parts.append(piece)
                    yield line(text=piece)
            except ModelAdapterError as exc:
                error = exc
                yield line(error=str(exc))
            finally:  # vale também se o navegador fechar no meio
                # síncrono de propósito: um await aqui seria cancelado junto e perderia a resposta
                if parts:
                    log_failed_models(own, info.get("failed_models", ()), conversation_id=conversation_id)
                    _save_reply(own, conversation_id, "".join(parts), info.get("model"), action="chat_completion",
                                duration_ms=int((time.perf_counter() - started) * 1000),
                                attempts=info.get("attempts", 1),
                                details_json={"first_token_ms": first_ms, "memories_used": used,
                                              "interrupted": error is not None})
                elif error:
                    _record_failure(own, conversation_id, user_id, body.model, error)

    return StreamingResponse(events(), media_type="application/x-ndjson")


@app.get("/api/v1/tasks", response_model=list[TaskOut], dependencies=[Depends(require_auth)])
def list_tasks(limit: int = 100, db: Session = Depends(get_db)) -> list[Task]:
    # cada tarefa carrega os arquivos que criou: sem limite a lista cresce sem parar
    safe_limit = max(1, min(limit, 500))
    return list(db.scalars(select(Task).order_by(Task.created_at.desc()).limit(safe_limit)).all())


@app.post(
    "/api/v1/tasks",
    response_model=TaskOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_auth)],
)
def create_task(body: TaskCreate, db: Session = Depends(get_db)) -> Task:
    if body.idempotency_key:
        existing = db.scalar(select(Task).where(Task.idempotency_key == body.idempotency_key))
        if existing:
            return existing

    task = Task(
        type=body.type,
        title=body.title,
        payload_json=body.payload,
        status="queued",
        idempotency_key=body.idempotency_key,
    )
    db.add(task)
    try:
        db.flush()  # gera task.id antes de o log referenciá-lo
    except IntegrityError:  # duas requisições com a mesma chave ao mesmo tempo
        db.rollback()
        if existing := db.scalar(select(Task).where(Task.idempotency_key == body.idempotency_key)):
            return existing
        raise
    db.add(
        ExecutionLog(
            task_id=task.id,
            action="task_enqueued",
            status="queued",
            attempts=0,
            verified=True,
            details_json={"type": task.type, "title": task.title},
        )
    )
    db.commit()
    db.refresh(task)
    return task


@app.get("/api/v1/tasks/{task_id}", response_model=TaskOut, dependencies=[Depends(require_auth)])
def get_task(task_id: str, db: Session = Depends(get_db)) -> Task:
    task = db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Tarefa não encontrada.")
    return task


@app.post("/api/v1/tasks/{task_id}/pause", response_model=TaskOut, dependencies=[Depends(require_auth)])
def pause_task(task_id: str, db: Session = Depends(get_db)) -> Task:
    task = db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Tarefa não encontrada.")
    if task.status not in ("queued", "running"):
        raise HTTPException(status_code=409, detail=f"Não é possível pausar tarefa em estado '{task.status}'.")
    task.status = "paused"
    task.updated_at = utcnow()
    db.add(ExecutionLog(task_id=task.id, action="task_paused", status="paused", verified=True))
    db.commit()
    db.refresh(task)
    return task


@app.post("/api/v1/tasks/{task_id}/resume", response_model=TaskOut, dependencies=[Depends(require_auth)])
def resume_task(task_id: str, db: Session = Depends(get_db)) -> Task:
    task = db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Tarefa não encontrada.")
    if task.status != "paused":
        raise HTTPException(status_code=409, detail=f"Não é possível retomar tarefa em estado '{task.status}'.")
    task.status = "queued"
    task.attempts = 0  # pausar não gasta tentativa
    task.error = None
    task.updated_at = utcnow()
    db.add(ExecutionLog(task_id=task.id, action="task_resumed", status="queued", verified=True))
    db.commit()
    db.refresh(task)
    return task


@app.post("/api/v1/tasks/{task_id}/approve", response_model=TaskOut, dependencies=[Depends(require_auth)])
def approve_task(task_id: str, db: Session = Depends(get_db)) -> Task:
    task = db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Tarefa não encontrada.")
    if task.status != "waiting_approval":
        raise HTTPException(status_code=409, detail="Não há nada aguardando aprovação.")
    # só um clique vence: dois pedidos juntos criariam estratégias e tarefas em dobro
    if not db.execute(update(Task).where(Task.id == task_id, Task.status == "waiting_approval")
                      .values(status="running"), execution_options={"synchronize_session": False}).rowcount:
        raise HTTPException(status_code=409, detail="Não há nada aguardando aprovação.")
    if task.type == "codigo":  # o worker testa numa cópia antes de gravar
        task.result_json = {**task.result_json, "approved": True}
        task.status, task.attempts, task.error = "queued", 0, None
        task.updated_at = utcnow()
        db.add(ExecutionLog(task_id=task.id, action="code_approved", status="queued", verified=True))
    else:
        adopted = approve_proposals(db, task)
        queued = 0
        if os.getenv("KWISATZ_SELFDEV") == "1":  # proposta de código vira tarefa, que terá a própria aprovação
            for p in task.result_json.get("proposals", []):
                if p["kind"] == "codigo":
                    db.add(Task(type="codigo", title=f"Código: {p['title']}"[:240],
                                payload_json={"goal": f"{p['title']}. {p['change']}"}))
                    queued += 1
        task.status = "completed"
        task.finished_at = utcnow()
        db.add(ExecutionLog(task_id=task.id, action="evolution_approved", status="completed", verified=True,
                            details_json={"strategies_adopted": adopted, "code_tasks": queued}))
    db.commit()
    db.refresh(task)
    return task


@app.post("/api/v1/tasks/{task_id}/rollback", response_model=TaskOut, dependencies=[Depends(require_auth)])
def rollback_task(task_id: str, db: Session = Depends(get_db)) -> Task:
    task = db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Tarefa não encontrada.")
    state = task.result_json or {}
    if task.type != "codigo" or not state.get("backup"):
        raise HTTPException(status_code=409, detail="Essa tarefa não tem mudança aplicada.")
    try:
        selfdev.check_enabled()
        files = selfdev.rollback(state["backup"])
    except selfdev.SelfDevError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    task.result_json = {**state, "backup": None,
                        "summary": f"Revertido: {', '.join(files)}. Reinicie o KWISATZ."}
    task.updated_at = utcnow()
    db.add(ExecutionLog(task_id=task.id, action="code_rollback", status="completed", verified=True))
    db.commit()
    db.refresh(task)
    return task


@app.get("/api/v1/models", dependencies=[Depends(require_auth)])
def list_models(db: Session = Depends(get_db)) -> dict:
    cfg = get_settings()
    providers = [("principal", cfg.llm_base_url, cfg.llm_api_key, cfg.llm_model), *cfg.extra_providers]
    return {
        "providers": [{"name": n, "model": mod, "cooling": is_cooling(url.rstrip("/"), mod)}
                      for n, url, _key, mod in providers],  # a chave nunca sai do servidor
        "stats": model_stats(db),
    }


@app.patch("/api/v1/memories/{memory_id}", response_model=MemoryOut, dependencies=[Depends(require_auth)])
def update_memory(memory_id: str, body: MemoryUpdate, db: Session = Depends(get_db)) -> Memory:
    mem = db.get(Memory, memory_id)
    if not mem:
        raise HTTPException(status_code=404, detail="Memória não encontrada.")
    mem.content = body.content.strip()
    mem.embedding_json = None  # o vetor era do texto antigo
    mem.tags_json = [t for t in (mem.tags_json or []) if t != "inferido"]  # o usuário confirmou/corrigiu
    mem.updated_at = utcnow()
    db.commit()
    db.refresh(mem)
    return mem


@app.post("/api/v1/tasks/{task_id}/cancel", response_model=TaskOut, dependencies=[Depends(require_auth)])
def cancel_task(task_id: str, db: Session = Depends(get_db)) -> Task:
    task = db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Tarefa não encontrada.")
    if task.status in ("completed", "cancelled"):
        raise HTTPException(status_code=409, detail=f"Tarefa já está em estado final '{task.status}'.")
    task.status = "cancelled"
    task.finished_at = utcnow()
    task.updated_at = utcnow()
    db.add(ExecutionLog(task_id=task.id, action="task_cancelled", status="cancelled", verified=True))
    db.commit()
    db.refresh(task)
    return task


@app.get("/api/v1/logs", response_model=list[ExecutionLogOut], dependencies=[Depends(require_auth)])
def list_logs(limit: int = 100, db: Session = Depends(get_db)) -> list[ExecutionLog]:
    safe_limit = max(1, min(limit, 500))
    return list(
        db.scalars(select(ExecutionLog).order_by(ExecutionLog.created_at.desc()).limit(safe_limit)).all()
    )


@app.get("/api/v1/memories", response_model=list[MemoryOut], dependencies=[Depends(require_auth)])
def list_memories(q: str | None = None, db: Session = Depends(get_db)) -> list[Memory]:
    if q and q.strip():
        return retrieve_relevant_memories(db, q.strip(), limit=50)
    return list(db.scalars(select(Memory).order_by(Memory.updated_at.desc()).limit(100)).all())


@app.post(
    "/api/v1/memories",
    response_model=MemoryOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_auth)],
)
def create_memory(body: MemoryCreate, db: Session = Depends(get_db)) -> Memory:
    return save_memory(
        db,
        content=body.content,
        kind=body.kind,
        tags=body.tags,
        importance=body.importance,
    )


@app.delete(
    "/api/v1/memories/{memory_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_auth)],
)
def delete_memory(memory_id: str, db: Session = Depends(get_db)) -> Response:
    mem = db.get(Memory, memory_id)
    if not mem:
        raise HTTPException(status_code=404, detail="Memória não encontrada.")
    db.delete(mem)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@app.get("/api/v1/export", dependencies=[Depends(require_auth)])
def export_all_data(db: Session = Depends(get_db)) -> dict:
    return {
        "conversations": [ConversationOut.model_validate(c).model_dump(mode="json") for c in db.scalars(select(Conversation)).all()],
        "messages": [MessageOut.model_validate(m).model_dump(mode="json") for m in db.scalars(select(Message)).all()],
        "memories": [MemoryOut.model_validate(m).model_dump(mode="json") for m in db.scalars(select(Memory)).all()],
        "tasks": [TaskOut.model_validate(t).model_dump(mode="json") for t in db.scalars(select(Task)).all()],
        "execution_logs": [ExecutionLogOut.model_validate(l).model_dump(mode="json") for l in db.scalars(select(ExecutionLog)).all()],
    }


def _event_marker() -> str:
    with SessionLocal() as db:  # só as colunas do marcador: result_json pode ter arquivos grandes
        task = db.execute(select(Task.id, Task.updated_at).order_by(Task.updated_at.desc()).limit(1)).first()
        log = db.scalar(select(ExecutionLog.id).order_by(ExecutionLog.created_at.desc()).limit(1))
    return f"{task[0] if task else ''}:{task[1] if task else ''}|{log or ''}"


@app.websocket("/ws/v1/events")
async def events_ws(websocket: WebSocket) -> None:
    # o token vem na primeira mensagem: na URL ele apareceria nos logs de acesso
    await websocket.accept()
    try:
        token = await asyncio.wait_for(websocket.receive_text(), timeout=10)
    except (asyncio.TimeoutError, WebSocketDisconnect, KeyError):
        token = None
    if not verify_token(token):
        await websocket.close(code=1008)
        return
    last_marker: str | None = None
    try:
        while True:
            marker = await asyncio.to_thread(_event_marker)  # banco fora do loop de eventos
            if marker != last_marker:
                last_marker = marker
                await websocket.send_json({"event": "refresh", "marker": marker})
            # esperar recebendo (e não dormindo) percebe o navegador que fechou
            try:
                await asyncio.wait_for(websocket.receive_text(), timeout=2.0)
            except asyncio.TimeoutError:
                pass
    except (WebSocketDisconnect, KeyError):  # KeyError: quadro binário
        return


@app.get("/sw.js")
def serve_sw() -> FileResponse:
    # precisa ser servido na raiz para o service worker controlar "/"
    return FileResponse(STATIC_DIR / "sw.js", media_type="text/javascript")


@app.get("/")
def serve_index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
