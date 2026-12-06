from .models import Application, Fact, Program, Task


def fact_json(fact: Fact) -> dict:
    source = fact.source
    return {
        "id": fact.id,
        "key": fact.key,
        "label": fact.label,
        "value": fact.value,
        "required": fact.required,
        "status": fact.status,
        "evidence_note": fact.evidence_note,
        "reviewed_at": fact.reviewed_at,
        "source": None
        if not source
        else {
            "id": source.id,
            "url": source.url,
            "title": source.title,
            "entry_year": source.entry_year,
            "entry_term": source.entry_term,
            "observed_at": source.observed_at,
        },
    }


def program_json(program: Program) -> dict:
    return {
        "id": program.id,
        "university": program.university,
        "title": program.title,
        "degree": program.degree,
        "location": program.location,
        "field": program.field,
        "entry_year": program.entry_year,
        "entry_term": program.entry_term,
        "official_url": program.official_url,
        "facts": [fact_json(f) for f in program.facts],
        "coverage_note": "Partial research snapshot; not a complete list of admissions requirements.",
    }


def task_json(task: Task) -> dict:
    return {"id": task.id, "title": task.title, "kind": task.kind, "completed": task.completed}


def application_json(application: Application) -> dict:
    return {
        "id": application.id,
        "program": program_json(application.program),
        "status": application.status,
        "created_at": application.created_at,
        "tasks": [task_json(t) for t in application.tasks],
    }
