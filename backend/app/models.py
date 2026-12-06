"""Workspace-local tables. identity.py selects an isolated database for each session."""

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import JSON, Boolean, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


def new_id() -> str:
    return str(uuid4())


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class Profile(Base):
    __tablename__ = "profiles"
    id: Mapped[int] = mapped_column(primary_key=True, default=1)
    data: Mapped[dict] = mapped_column(JSON, default=dict)


class Evidence(Base):
    __tablename__ = "evidence"
    __table_args__ = (UniqueConstraint("profile_id", "kind"),)
    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_id)
    profile_id: Mapped[int] = mapped_column(ForeignKey("profiles.id"))
    kind: Mapped[str] = mapped_column(String(50))
    status: Mapped[str] = mapped_column(String(30), default="unknown")
    updated_at: Mapped[str] = mapped_column(String(40), default=now_iso)


class Program(Base):
    __tablename__ = "programs"
    __table_args__ = (UniqueConstraint("official_url", "entry_year", "entry_term"),)
    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_id)
    university: Mapped[str] = mapped_column(String(180))
    title: Mapped[str] = mapped_column(String(200))
    degree: Mapped[str] = mapped_column(String(40))
    location: Mapped[str] = mapped_column(String(160))
    field: Mapped[str] = mapped_column(String(120))
    entry_year: Mapped[int]
    entry_term: Mapped[str] = mapped_column(String(20))
    official_url: Mapped[str] = mapped_column(String(1000))
    official_domain: Mapped[str] = mapped_column(String(160))
    sources: Mapped[list["Source"]] = relationship(cascade="all, delete-orphan")
    facts: Mapped[list["Fact"]] = relationship(cascade="all, delete-orphan")


class Source(Base):
    __tablename__ = "sources"
    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_id)
    program_id: Mapped[str] = mapped_column(ForeignKey("programs.id"))
    url: Mapped[str] = mapped_column(String(1000))
    title: Mapped[str] = mapped_column(String(200))
    # A page can be official yet have no evidence of the target entry cycle.
    entry_year: Mapped[int | None]
    entry_term: Mapped[str | None] = mapped_column(String(20))
    observed_at: Mapped[str] = mapped_column(String(40), default=now_iso)


class Fact(Base):
    __tablename__ = "facts"
    __table_args__ = (UniqueConstraint("program_id", "key"),)
    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_id)
    program_id: Mapped[str] = mapped_column(ForeignKey("programs.id"))
    key: Mapped[str] = mapped_column(String(50))
    label: Mapped[str] = mapped_column(String(120))
    value: Mapped[str | None] = mapped_column(String(2000))
    required: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(30), default="needs_review")
    source_id: Mapped[str | None] = mapped_column(ForeignKey("sources.id"))
    evidence_note: Mapped[str | None] = mapped_column(String(2000))
    reviewed_at: Mapped[str | None] = mapped_column(String(40))
    source: Mapped[Source | None] = relationship()


class Application(Base):
    __tablename__ = "applications"
    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_id)
    program_id: Mapped[str] = mapped_column(ForeignKey("programs.id"), unique=True)
    status: Mapped[str] = mapped_column(String(30), default="researching")
    created_at: Mapped[str] = mapped_column(String(40), default=now_iso)
    program: Mapped[Program] = relationship()
    tasks: Mapped[list["Task"]] = relationship(
        cascade="all, delete-orphan", order_by="Task.created_at"
    )


class Task(Base):
    __tablename__ = "tasks"
    __table_args__ = (UniqueConstraint("application_id", "origin_key"),)
    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_id)
    application_id: Mapped[str] = mapped_column(ForeignKey("applications.id"))
    title: Mapped[str] = mapped_column(String(240))
    kind: Mapped[str] = mapped_column(String(30), default="custom")
    origin_key: Mapped[str | None] = mapped_column(String(100))
    completed: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[str] = mapped_column(String(40), default=now_iso)
