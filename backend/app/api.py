from urllib.parse import urlparse
import os

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .models import Application, Evidence, Fact, Profile, Program, Source, Task, now_iso
from .rules import MATERIAL_KEYS, analyze_program, task_candidates
from .schemas import (
    ApplicationInput,
    ApplicationPatch,
    FactPatch,
    ProfileInput,
    ProgramInput,
    TaskInput,
    TaskPatch,
)
from .seed import add_empty_facts
from .serialization import application_json, fact_json, program_json, task_json


def build_router(session_factory) -> APIRouter:
    router = APIRouter(prefix="/api/v1")

    def db_session():
        with session_factory() as session:
            yield session

    def get_or_404(session: Session, model, item_id):
        obj = session.get(model, item_id)
        if obj is None:
            raise HTTPException(404, "Item not found.")
        return obj

    def read_evidence(session: Session):
        return {
            e.kind: e.status
            for e in session.scalars(select(Evidence).where(Evidence.profile_id == 1))
        }

    @router.get("/health")
    def health(session: Session = Depends(db_session)):
        session.execute(select(1))
        return {
            "status": "ok",
            "milestone": "guided-advising",
            "research_available": bool(os.getenv("DEEPSEEK_API_KEY", "").strip()),
            "workspace_mode": "isolated_guest_and_account",
            "database": session.bind.dialect.name,
        }

    @router.get("/profile")
    def read_profile(session: Session = Depends(db_session)):
        profile = session.get(Profile, 1)
        return ProfileInput(
            **{**(profile.data if profile else {}), **read_evidence(session)}
        ).model_dump()

    @router.put("/profile")
    def update_profile(payload: ProfileInput, session: Session = Depends(db_session)):
        data = payload.model_dump()
        profile = session.get(Profile, 1)
        if not profile:
            profile = Profile(id=1)
            session.add(profile)
        profile.data = {k: v for k, v in data.items() if k not in MATERIAL_KEYS}
        session.flush()
        existing = {
            e.kind: e for e in session.scalars(select(Evidence).where(Evidence.profile_id == 1))
        }
        for key in MATERIAL_KEYS:
            item = existing.get(key)
            if not item:
                item = Evidence(profile_id=1, kind=key)
                session.add(item)
            item.status = data[key]
            item.updated_at = now_iso()
        session.commit()
        return data

    @router.get("/programs")
    def list_programs(q: str = "", session: Session = Depends(db_session)):
        programs = session.scalars(
            select(Program).order_by(Program.university, Program.title)
        ).all()
        query = q.strip().casefold()
        return [
            program_json(p)
            for p in programs
            if not query or query in f"{p.university} {p.title} {p.field}".casefold()
        ]

    @router.post("/programs", status_code=201)
    def create_program(payload: ProgramInput, session: Session = Depends(db_session)):
        data = payload.model_dump(mode="json")
        data["official_domain"] = urlparse(data["official_url"]).hostname
        program = Program(**data)
        session.add(program)
        try:
            session.flush()
            add_empty_facts(session, program)
            session.commit()
        except IntegrityError:
            session.rollback()
            raise HTTPException(409, "This program URL and entry cycle already exist.")
        session.refresh(program)
        return program_json(program)

    @router.get("/programs/{program_id}")
    def get_program(program_id: str, session: Session = Depends(db_session)):
        return program_json(get_or_404(session, Program, program_id))

    @router.get("/programs/{program_id}/gaps")
    def gaps(program_id: str, session: Session = Depends(db_session)):
        program = get_or_404(session, Program, program_id)
        return {
            "program_id": program.id,
            "scope": "self_reported_material_readiness",
            "items": analyze_program(program, read_evidence(session)),
        }

    @router.patch("/facts/{fact_id}")
    def review_fact(fact_id: str, payload: FactPatch, session: Session = Depends(db_session)):
        fact = get_or_404(session, Fact, fact_id)
        program = get_or_404(session, Program, fact.program_id)
        if payload.status == "reviewed":
            host = payload.source_url.host.lower()
            domain = program.official_domain.lower()
            if host != domain and not host.endswith("." + domain):
                raise HTTPException(
                    422, "A reviewed fact must cite this university's official domain."
                )
            if (
                payload.source_entry_year != program.entry_year
                or payload.source_entry_term != program.entry_term
            ):
                raise HTTPException(
                    422,
                    "Confirm that the source applies to this program's target entry year and term.",
                )
        source = None
        if payload.source_url:
            source = Source(
                program_id=program.id,
                url=str(payload.source_url),
                title=f"User review · {fact.label}",
                entry_year=payload.source_entry_year,
                entry_term=payload.source_entry_term,
            )
            session.add(source)
            session.flush()
        fact.value = payload.value or None
        fact.status = payload.status
        fact.required = payload.required
        fact.source = source
        fact.evidence_note = payload.evidence_note or None
        fact.reviewed_at = now_iso() if payload.status == "reviewed" else None
        session.commit()
        return fact_json(fact)

    @router.get("/applications")
    def applications(session: Session = Depends(db_session)):
        return [
            application_json(a)
            for a in session.scalars(select(Application).order_by(Application.created_at))
        ]

    @router.post("/applications")
    def save_application(payload: ApplicationInput, session: Session = Depends(db_session)):
        get_or_404(session, Program, payload.program_id)
        application = session.scalar(
            select(Application).where(Application.program_id == payload.program_id)
        )
        if not application:
            application = Application(program_id=payload.program_id)
            session.add(application)
            try:
                session.commit()
            except IntegrityError:
                session.rollback()
                application = session.scalar(
                    select(Application).where(Application.program_id == payload.program_id)
                )
        return application_json(application)

    @router.patch("/applications/{application_id}")
    def update_application(
        application_id: str, payload: ApplicationPatch, session: Session = Depends(db_session)
    ):
        application = get_or_404(session, Application, application_id)
        application.status = payload.status
        session.commit()
        return application_json(application)

    @router.post("/applications/{application_id}/plan")
    def generate_plan(application_id: str, session: Session = Depends(db_session)):
        application = get_or_404(session, Application, application_id)
        existing = {t.origin_key: t for t in application.tasks if t.origin_key}
        for draft in task_candidates(application.program, read_evidence(session)):
            if draft["origin_key"] not in existing:
                session.add(Task(application_id=application.id, **draft))
            elif not existing[draft["origin_key"]].completed:
                item = existing[draft["origin_key"]]
                item.title = draft["title"]
                item.kind = draft["kind"]
        session.commit()
        session.expire(application, ["tasks"])
        return application_json(application)

    @router.post("/applications/{application_id}/tasks", status_code=201)
    def create_task(
        application_id: str, payload: TaskInput, session: Session = Depends(db_session)
    ):
        get_or_404(session, Application, application_id)
        task = Task(application_id=application_id, title=payload.title)
        session.add(task)
        session.commit()
        return task_json(task)

    @router.patch("/tasks/{task_id}")
    def update_task(task_id: str, payload: TaskPatch, session: Session = Depends(db_session)):
        task = get_or_404(session, Task, task_id)
        task.completed = payload.completed
        session.commit()
        return task_json(task)

    @router.post("/programs/{program_id}/research")
    def research(program_id: str, session: Session = Depends(db_session)):
        get_or_404(session, Program, program_id)
        raise HTTPException(501, "Use /api/v1/advising/jobs to start a persistent research task.")

    return router
