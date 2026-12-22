"""indexes for the columns every list and poll sorts by

Revision ID: 0004_indexes
Revises: 0003_memory_embeddings
"""
from alembic import op

revision = "0004_indexes"
down_revision = "0003_memory_embeddings"
branch_labels = None
depends_on = None

INDEXES = (
    ("ix_tasks_created_at", "tasks", ["created_at"]),
    ("ix_tasks_updated_at", "tasks", ["updated_at"]),
    ("ix_messages_conversation_created", "messages", ["conversation_id", "created_at"]),
    ("ix_memories_updated_at", "memories", ["updated_at"]),
)


def upgrade() -> None:
    for name, table, columns in INDEXES:
        op.create_index(name, table, columns)


def downgrade() -> None:
    for name, table, _ in INDEXES:
        op.drop_index(name, table_name=table)
