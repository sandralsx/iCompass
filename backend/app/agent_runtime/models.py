from sqlalchemy import JSON, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from ..database import Base
from ..models import new_id, now_iso


class RuntimeTrace(Base):
    """Metadata only. Source text and private prompts are deliberately excluded."""

    __tablename__ = 'agent_runtime_trace'
    __table_args__ = (UniqueConstraint('run_id', 'sequence'),)
    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_id)
    run_id: Mapped[str] = mapped_column(String(64), index=True)
    sequence: Mapped[int]
    event: Mapped[str] = mapped_column(String(80))
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[str] = mapped_column(String(40), default=now_iso)


class RunCheckpoint(Base):
    """Research state and commit receipt, isolated in the owning workspace database."""

    __tablename__ = 'agent_run_checkpoints'
    run_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    version: Mapped[int] = mapped_column(default=1)
    signature: Mapped[str] = mapped_column(String(64))
    state: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_at: Mapped[str] = mapped_column(String(40), default=now_iso)
