"""Pydantic schemas for KWISATZ HTTP API."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field


class ConversationCreate(BaseModel):
    title: str = Field(default="Nova conversa", min_length=1, max_length=200)


class ConversationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    title: str
    created_at: datetime
    updated_at: datetime


class MessageCreate(BaseModel):
    content: str = Field(min_length=1, max_length=32000)
    model: str | None = Field(default=None, max_length=120)


class MessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    conversation_id: str
    role: str
    content: str
    model: str | None
    created_at: datetime


class ChatExchangeOut(BaseModel):
    user_message: MessageOut
    assistant_message: MessageOut


class TaskCreate(BaseModel):
    type: Literal["research_topic", "agent", "evolve", "codigo"] = "research_topic"
    title: str = Field(min_length=1, max_length=240)
    payload: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str | None = Field(default=None, max_length=128)


class TaskOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    type: str
    title: str
    payload_json: dict[str, Any]
    status: str
    result_json: dict[str, Any] | None
    error: str | None
    idempotency_key: str | None
    attempts: int
    max_attempts: int
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class ExecutionLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    task_id: str | None
    conversation_id: str | None
    action: str
    model: str | None
    duration_ms: int
    cost_usd: float | None
    status: str
    error: str | None
    attempts: int
    verified: bool
    details_json: dict[str, Any] | None
    created_at: datetime


class MemoryCreate(BaseModel):
    kind: str = Field(default="episodic", max_length=32)
    content: str = Field(min_length=1, max_length=8000)
    tags: list[str] = Field(default_factory=list)
    importance: float = Field(default=0.5, ge=0.0, le=1.0)


class MemoryUpdate(BaseModel):
    content: str = Field(min_length=1, max_length=8000)


class MemoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    kind: str
    content: str
    tags_json: list[str]
    source_conversation_id: str | None
    importance: float
    created_at: datetime
    updated_at: datetime
