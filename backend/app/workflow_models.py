"""Additive, workspace-scoped business records and durable operations."""

from sqlalchemy import JSON, String, Text, UniqueConstraint, Float
from sqlalchemy.orm import Mapped, mapped_column
from .database import Base
from .models import new_id, now_iso


class WorkflowRecord(Base):
    __tablename__ = "workflow_records"
    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_id)
    kind: Mapped[str] = mapped_column(String(40), index=True)
    revision: Mapped[int] = mapped_column(default=1)
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[str] = mapped_column(String(40), default=now_iso)
    updated_at: Mapped[str] = mapped_column(String(40), default=now_iso)


class WorkflowRevision(Base):
    __tablename__ = "workflow_revisions"
    __table_args__ = (UniqueConstraint("record_id", "revision"),)
    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_id)
    record_id: Mapped[str] = mapped_column(String(64), index=True)
    revision: Mapped[int]
    data: Mapped[dict] = mapped_column(JSON)
    reason: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[str] = mapped_column(String(40), default=now_iso)


class WorkflowRun(Base):
    __tablename__ = "workflow_runs"
    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_id)
    fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    request_key: Mapped[str | None] = mapped_column(String(120), unique=True, nullable=True)
    kind: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(24), default="queued")
    payload: Mapped[dict] = mapped_column(JSON)
    result: Mapped[dict] = mapped_column(JSON, default=dict)
    events: Mapped[list] = mapped_column(JSON, default=list)
    usage: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    worker: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[str] = mapped_column(String(40), default=now_iso)
    updated_at: Mapped[str] = mapped_column(String(40), default=now_iso)


class WorkflowSchema(Base):
    __tablename__ = "workflow_schema"
    version: Mapped[int] = mapped_column(primary_key=True)
    applied_at: Mapped[str] = mapped_column(String(40), default=now_iso)


class QueueJob(Base):
    """Workspace-local durable queue; Run and delivery are committed together."""

    __tablename__ = 'workflow_queue_jobs'
    run_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    status: Mapped[str] = mapped_column(String(24), index=True, default='ready')
    lease_token: Mapped[str | None] = mapped_column(String(64), nullable=True)
    lease_until: Mapped[float] = mapped_column(Float, default=0)
    worker: Mapped[str | None] = mapped_column(String(64), nullable=True)
    attempts: Mapped[int] = mapped_column(default=0)
    updated_at: Mapped[str] = mapped_column(String(40), default=now_iso)


class AgentTask(Base):
    """Workspace-local task dependency; its Run owns execution state."""

    __tablename__ = 'workflow_agent_tasks'
    __table_args__ = (UniqueConstraint('parent_id', 'task_key'),)
    run_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    parent_id: Mapped[str] = mapped_column(String(64), index=True)
    task_key: Mapped[str] = mapped_column(String(100))
    agent: Mapped[str] = mapped_column(String(24))
    dependencies: Mapped[list] = mapped_column(JSON, default=list)
