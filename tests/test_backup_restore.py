"""Automated backup and restore verification test."""

from __future__ import annotations

from pathlib import Path
from sqlalchemy import delete, select

from app.backup import export_backup
from app.models import Conversation, ExecutionLog, Memory, Message, Task
from app.restore import restore_backup


def test_backup_and_restore_roundtrip(isolated_db, tmp_path: Path):
    backup_file = tmp_path / "kwisatz-test.json.gz"

    with isolated_db() as db:
        conv = Conversation(title="Conversa Persistida")
        db.add(conv)
        db.flush()

        msg = Message(conversation_id=conv.id, role="user", content="Guardar memória")
        mem = Memory(kind="semantic", content="Usuário prefere Python", tags_json=["python"], importance=0.9)
        task = Task(type="research_topic", title="Pesquisar Lua", payload_json={"topic": "Lua"}, status="completed")
        db.add_all([msg, mem, task])
        db.flush()

        log = ExecutionLog(
            task_id=task.id,
            conversation_id=conv.id,
            action="task_execute:research_topic",
            model="fake-model",
            duration_ms=42,
            status="completed",
            verified=True,
        )
        db.add(log)
        db.commit()

        summary = export_backup(db, backup_file)
        assert summary["conversations"] == 1
        assert summary["messages"] == 1
        assert summary["memories"] == 1
        assert summary["tasks"] == 1
        assert summary["execution_logs"] == 1

        # Wipe database completely
        db.execute(delete(ExecutionLog))
        db.execute(delete(Memory))
        db.execute(delete(Message))
        db.execute(delete(Task))
        db.execute(delete(Conversation))
        db.commit()

        assert db.scalars(select(Conversation)).all() == []

        # Restore from backup
        restored = restore_backup(db, backup_file)
        assert restored["conversations"] == 1
        assert restored["messages"] == 1
        assert restored["memories"] == 1
        assert restored["tasks"] == 1
        assert restored["execution_logs"] == 1

        restored_conv = db.scalar(select(Conversation))
        restored_msg = db.scalar(select(Message))
        restored_mem = db.scalar(select(Memory))
        restored_task = db.scalar(select(Task))
        restored_log = db.scalar(select(ExecutionLog))
        assert restored_conv.title == "Conversa Persistida"
        assert restored_msg.content == "Guardar memória"
        assert restored_mem.content == "Usuário prefere Python"
        assert restored_task.title == "Pesquisar Lua"
        assert restored_log.verified is True
