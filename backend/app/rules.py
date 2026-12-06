"""Material readiness only. No admission prediction or semantic eligibility claim."""

from .models import Fact, Program

MATERIAL_KEYS = {
    "resume",
    "transcript",
    "statement",
    "recommendations",
    "video_essay",
    "coding_assessment",
}


def evidence_matches_cycle(program: Program, fact: Fact) -> bool:
    return bool(
        fact.source
        and fact.source.entry_year == program.entry_year
        and fact.source.entry_term == program.entry_term
    )


def assess_material(program: Program, fact: Fact, evidence: dict[str, str]) -> dict:
    base = {
        "key": fact.key,
        "label": fact.label,
        "requirement": fact.value,
        "fact_id": fact.id,
        "evidence_status": evidence.get(fact.key, "unknown"),
    }
    if fact.status != "reviewed" or not evidence_matches_cycle(program, fact):
        return {
            **base,
            "status": "information_needed",
            "reason": "Confirm this requirement and its entry cycle before assessing readiness.",
        }
    if not fact.required:
        return {
            **base,
            "status": "not_required",
            "reason": "Reviewed as not required for this intake.",
        }
    readiness = evidence.get(fact.key, "unknown")
    states = {
        "unknown": ("information_needed", "Your preparation status has not been provided."),
        "not_started": ("unmet", "This required material has not been prepared."),
        "preparing": ("partial", "You are preparing this material."),
        "ready": (
            "met",
            "You marked this material ready. Content and program-specific details still need your final check.",
        ),
    }
    status, reason = states[readiness]
    return {**base, "status": status, "reason": reason}


def analyze_program(program: Program, evidence: dict[str, str]) -> list[dict]:
    return [
        assess_material(program, fact, evidence)
        for fact in program.facts
        if fact.key in MATERIAL_KEYS
    ]


def task_candidates(program: Program, evidence: dict[str, str]):
    for gap in analyze_program(program, evidence):
        if gap["status"] in {"met", "not_required"}:
            continue
        if gap["status"] == "information_needed":
            yield {
                "origin_key": f"material:{gap['key']}",
                "kind": "confirm",
                "title": f"Confirm {gap['label'].lower()} requirement and preparation status",
            }
        else:
            yield {
                "origin_key": f"material:{gap['key']}",
                "kind": "prepare",
                "title": f"Prepare {gap['label'].lower()}",
            }
    for fact in program.facts:
        if fact.key in {"deadline", "tuition", "language"} and (
            fact.status != "reviewed" or not evidence_matches_cycle(program, fact)
        ):
            yield {
                "origin_key": f"verify:{fact.key}",
                "kind": "confirm",
                "title": f"Verify {fact.label.lower()} for {program.entry_term.title()} {program.entry_year}",
            }
