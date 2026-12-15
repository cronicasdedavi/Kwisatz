"""Portable backup command for KWISATZ (`python -m app.backup [arquivo.json.gz]`)."""

from __future__ import annotations

import gzip
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import SessionLocal
from app.models import Conversation, ExecutionLog, Memory, Message, Task


def _dt(val: datetime | None) -> str | None:
    return val.isoformat() if val else None


def export_backup(db: Session, output_path: Path) -> dict:
    conversations = db.scalars(select(Conversation).order_by(Conversation.created_at)).all()
    messages = db.scalars(select(Message).order_by(Message.created_at)).all()
    memories = db.scalars(select(Memory).order_by(Memory.created_at)).all()
    tasks = db.scalars(select(Task).order_by(Task.created_at)).all()
    logs = db.scalars(select(ExecutionLog).order_by(ExecutionLog.created_at)).all()

    payload = {
        "schema_version": "0003_memory_embeddings",
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "conversations": [
            {
                "id": c.id,
                "title": c.title,
                "created_at": _dt(c.created_at),
                "updated_at": _dt(c.updated_at),
            }
            for c in conversations
        ],
        "messages": [
            {
                "id": m.id,
                "conversation_id": m.conversation_id,
                "role": m.role,
                "content": m.content,
                "model": m.model,
                "created_at": _dt(m.created_at),
            }
            for m in messages
        ],
        "memories": [
            {
                "id": m.id,
                "kind": m.kind,
                "content": m.content,
                "tags_json": m.tags_json,
                "source_conversation_id": m.source_conversation_id,
                "importance": m.importance,
                "created_at": _dt(m.created_at),
                "updated_at": _dt(m.updated_at),
            }
            for m in memories
        ],
        "tasks": [
            {
                "id": t.id,
                "type": t.type,
                "title": t.title,
                "payload_json": t.payload_json,
                "status": t.status,
                "result_json": t.result_json,
                "error": t.error,
                "idempotency_key": t.idempotency_key,
                "attempts": t.attempts,
                "max_attempts": t.max_attempts,
                "created_at": _dt(t.created_at),
                "updated_at": _dt(t.updated_at),
                "started_at": _dt(t.started_at),
                "finished_at": _dt(t.finished_at),
            }
            for t in tasks
        ],
        "execution_logs": [
            {
                "id": l.id,
                "task_id": l.task_id,
                "conversation_id": l.conversation_id,
                "action": l.action,
                "model": l.model,
                "duration_ms": l.duration_ms,
                "cost_usd": l.cost_usd,
                "status": l.status,
                "error": l.error,
                "attempts": l.attempts,
                "verified": l.verified,
                "details_json": l.details_json,
                "created_at": _dt(l.created_at),
            }
            for l in logs
        ],
    }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(output_path, "wt", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)

    return {
        "path": str(output_path),
        "conversations": len(conversations),
        "messages": len(messages),
        "memories": len(memories),
        "tasks": len(tasks),
        "execution_logs": len(logs),
    }


def main() -> None:
    default_name = f"backups/kwisatz-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}.json.gz"
    target = Path(sys.argv[1] if len(sys.argv) > 1 else default_name)
    with SessionLocal() as db:
        summary = export_backup(db, target)
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
