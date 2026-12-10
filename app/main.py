"""KWISATZ FastAPI core application (HTTP + WebSocket + static PWA)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from fastapi import Depends, FastAPI, HTTPException, WebSocket, WebSocketDisconnect, status
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.llm import ModelAdapterError, get_model_adapter
from app.auth import require_auth, verify_ws_token
from app.db import SessionLocal, get_db
from app.models import Conversation, ExecutionLog, Message, Task, utcnow
from app.schemas import (
    ChatExchangeOut,
    ConversationCreate,
    ConversationOut,
    ExecutionLogOut,
    MessageCreate,
    MessageOut,
    TaskCreate,
    TaskOut,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"

app = FastAPI(title="KWISATZ Core", version="0.1.0")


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
    conv = db.get(Conversation, conversation_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversa não encontrada.")

    user_msg = Message(conversation_id=conversation_id, role="user", content=body.content)
    db.add(user_msg)
    conv.updated_at = utcnow()
    db.commit()
    db.refresh(user_msg)

    history = db.scalars(
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at.asc())
    ).all()
    prompt_messages = [
        {
            "role": "system",
            "content": (
                "Você é o KWISATZ, um agente de IA pessoal de longo prazo. "
                "Responda de forma clara, honesta e objetiva. "
                "Nunca invente fatos, execuções ou fontes."
            ),
        },
        *[{"role": m.role, "content": m.content} for m in history],
    ]

    adapter = get_model_adapter()
    try:
        llm_resp = await adapter.chat(prompt_messages, model=body.model)
    except ModelAdapterError as exc:
        db.add(
            ExecutionLog(
                conversation_id=conversation_id,
                action="chat_completion",
                model=body.model,
                duration_ms=0,
                status="failed",
                error=str(exc),
                attempts=1,
                verified=False,
            )
        )
        db.commit()
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    assistant_msg = Message(
        conversation_id=conversation_id,
        role="assistant",
        content=llm_resp.content,
        model=llm_resp.model,
    )
    db.add(assistant_msg)
    conv.updated_at = utcnow()
    db.add(
        ExecutionLog(
            conversation_id=conversation_id,
            action="chat_completion",
            model=llm_resp.model,
            duration_ms=llm_resp.duration_ms,
            cost_usd=llm_resp.cost_usd,
            status="completed",
            attempts=1,
            verified=bool(llm_resp.content.strip()),
            details_json={"usage": llm_resp.usage} if llm_resp.usage else None,
        )
    )
    db.commit()
    db.refresh(assistant_msg)
    return ChatExchangeOut(
        user_message=MessageOut.model_validate(user_msg),
        assistant_message=MessageOut.model_validate(assistant_msg),
    )


@app.get("/api/v1/tasks", response_model=list[TaskOut], dependencies=[Depends(require_auth)])
def list_tasks(db: Session = Depends(get_db)) -> list[Task]:
    return list(db.scalars(select(Task).order_by(Task.created_at.desc())).all())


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
    if task.status not in ("paused", "waiting_approval"):
        raise HTTPException(status_code=409, detail=f"Não é possível retomar tarefa em estado '{task.status}'.")
    task.status = "queued"
    task.updated_at = utcnow()
    db.add(ExecutionLog(task_id=task.id, action="task_resumed", status="queued", verified=True))
    db.commit()
    db.refresh(task)
    return task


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


@app.websocket("/ws/v1/events")
async def events_ws(websocket: WebSocket, authorized: bool = Depends(verify_ws_token)) -> None:
    if not authorized:
        await websocket.close(code=1008)
        return
    await websocket.accept()
    last_marker: str | None = None
    try:
        while True:
            with SessionLocal() as db:
                latest_task = db.scalar(select(Task).order_by(Task.updated_at.desc()).limit(1))
                latest_log = db.scalar(select(ExecutionLog).order_by(ExecutionLog.created_at.desc()).limit(1))
                marker = f"{latest_task.id if latest_task else ''}:{latest_task.updated_at if latest_task else ''}|{latest_log.id if latest_log else ''}"
                if marker != last_marker:
                    last_marker = marker
                    await websocket.send_json({"event": "refresh", "marker": marker})
            await asyncio.sleep(2.0)
    except WebSocketDisconnect:
        return


@app.get("/")
def serve_index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
