"""Portable restore command for KWISATZ (`python -m app.restore <arquivo.json.gz>`)."""

from __future__ import annotations

import gzip
import json
import sys
from datetime import datetime
from pathlib import Path
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.db import SessionLocal
from app.models import Conversation, ExecutionLog, Memory, Message, Task


def _parse_dt(val: str | None) -> datetime | None:
    return datetime.fromisoformat(val) if val else None


def restore_backup(db: Session, input_path: Path) -> dict:
    with gzip.open(input_path, "rt", encoding="utf-8") as fh:
        payload = json.load(fh)

    # confere o arquivo ANTES de apagar: um arquivo errado não pode zerar o banco
    sections = ["conversations", "messages", "tasks", "execution_logs"]
    version = payload.get("schema_version") if isinstance(payload, dict) else None
    if version != "0001_initial":  # o primeiro formato não tinha memórias
        sections.append("memories")
    if not version or not all(isinstance(payload.get(s), list) for s in sections):
        raise ValueError("Isto não é um backup do KWISATZ; nada foi apagado.")

    # Clear in reverse dependency order before restoring snapshot
    db.execute(delete(ExecutionLog))
    if "memories" in sections:
        db.execute(delete(Memory))
    db.execute(delete(Message))
    db.execute(delete(Task))
    db.execute(delete(Conversation))
    db.flush()

    for c in payload.get("conversations", []):
        db.add(
            Conversation(
                id=c["id"],
                title=c["title"],
                created_at=_parse_dt(c.get("created_at")),
                updated_at=_parse_dt(c.get("updated_at")),
            )
        )

    for m in payload.get("messages", []):
        db.add(
            Message(
                id=m["id"],
                conversation_id=m["conversation_id"],
                role=m["role"],
                content=m["content"],
                model=m.get("model"),
                created_at=_parse_dt(m.get("created_at")),
            )
        )

    for mem in payload.get("memories", []):
        db.add(
            Memory(
                id=mem["id"],
                kind=mem.get("kind", "episodic"),
                content=mem["content"],
                tags_json=mem.get("tags_json") or [],
                source_conversation_id=mem.get("source_conversation_id"),
                importance=mem.get("importance", 0.5),
                created_at=_parse_dt(mem.get("created_at")),
                updated_at=_parse_dt(mem.get("updated_at")),
            )
        )

    for t in payload.get("tasks", []):
        db.add(
            Task(
                id=t["id"],
                type=t["type"],
                title=t["title"],
                payload_json=t.get("payload_json") or {},
                status=t["status"],
                result_json=t.get("result_json"),
                error=t.get("error"),
                idempotency_key=t.get("idempotency_key"),
                attempts=t.get("attempts", 0),
                max_attempts=t.get("max_attempts", 3),
                created_at=_parse_dt(t.get("created_at")),
                updated_at=_parse_dt(t.get("updated_at")),
                started_at=_parse_dt(t.get("started_at")),
                finished_at=_parse_dt(t.get("finished_at")),
            )
        )

    db.flush()

    for l in payload.get("execution_logs", []):
        db.add(
            ExecutionLog(
                id=l["id"],
                task_id=l.get("task_id"),
                conversation_id=l.get("conversation_id"),
                action=l["action"],
                model=l.get("model"),
                duration_ms=l.get("duration_ms", 0),
                cost_usd=l.get("cost_usd"),
                status=l["status"],
                error=l.get("error"),
                attempts=l.get("attempts", 1),
                verified=bool(l.get("verified", False)),
                details_json=l.get("details_json"),
                created_at=_parse_dt(l.get("created_at")),
            )
        )

    db.commit()
    return {
        "restored_from": str(input_path),
        "conversations": len(payload.get("conversations", [])),
        "messages": len(payload.get("messages", [])),
        "memories": len(payload.get("memories", [])),
        "tasks": len(payload.get("tasks", [])),
        "execution_logs": len(payload.get("execution_logs", [])),
    }


def main() -> None:
    if len(sys.argv) < 2:
        raise SystemExit("Uso: python -m app.restore <caminho-do-backup.json.gz>")
    source = Path(sys.argv[1])
    if not source.exists():
        raise SystemExit(f"Arquivo não encontrado: {source}")
    with SessionLocal() as db:
        summary = restore_backup(db, source)
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
