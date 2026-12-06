"""Small, explicitly partial source snapshot. Never reseed over user edits.

Sources were inspected 2026-10-17. General or inferred-cycle facts stay pending.
Only Berkeley's deadline explicitly names Fall 2027 on the source page.
"""

from sqlalchemy.orm import Session

from .models import Fact, Program, Source

FACTS = [
    ("curriculum", "Program focus"),
    ("duration", "Duration"),
    ("deadline", "Application deadline"),
    ("tuition", "Tuition & fees"),
    ("resume", "Resume / CV"),
    ("transcript", "Transcripts"),
    ("statement", "Statement of purpose"),
    ("recommendations", "Recommendation letters"),
    ("video_essay", "Video essay"),
    ("coding_assessment", "Coding assessment"),
    ("language", "English proficiency"),
]

SEEDS = [
    {
        "id": "cmu-mscs-fall-2027",
        "university": "Carnegie Mellon University",
        "title": "Master of Science in Computer Science",
        "degree": "MSCS",
        "location": "Pittsburgh, PA",
        "field": "Computer Science",
        "official_domain": "cmu.edu",
        "official_url": "https://csd.cs.cmu.edu/academics/masters/admissions",
        "source_title": "CSD Master's Programs Admissions · MSCS section",
        "values": {
            "deadline": (
                "December 9, 2026 · 3 p.m. EST",
                False,
                "MSCS final deadline; the page lists the 2026 application window. Confirm that it is the intended Fall 2027 intake.",
            ),
            "resume": (
                "PDF resume or CV",
                True,
                "The MSCS document list includes a resume or CV in PDF format.",
            ),
            "transcript": (
                "Recent transcripts from every institution attended",
                True,
                "The MSCS section requests a recent transcript PDF from each college or university attended.",
            ),
            "statement": (
                "One- or two-page statement of purpose",
                True,
                "Discuss interests, experience and reasons for pursuing the degree.",
            ),
            "recommendations": (
                "Three letters; at least two from faculty or recent employers",
                True,
                "The MSCS section gives a three-letter requirement and specifies the preferred authors for two.",
            ),
            "language": (
                "Conditional language-testing policy; review the official details",
                False,
                "Requirements depend on language and visa circumstances. This snapshot does not infer eligibility.",
            ),
        },
    },
    {
        "id": "cmu-mse-fall-2027",
        "university": "Carnegie Mellon University",
        "title": "Master of Software Engineering",
        "degree": "MSE",
        "location": "Pittsburgh, PA",
        "field": "Software Engineering",
        "official_domain": "cmu.edu",
        "official_url": "https://mse.s3d.cmu.edu/applicants/mse-as/apply.html",
        "source_title": "MSE on-campus · How to Apply",
        "values": {
            "deadline": (
                "December 9, 2026 · 3 p.m. EST",
                False,
                "The application timeline lists this deadline and decisions in March 2027. Confirm the target intake.",
            ),
            "resume": ("Resume or CV", True, "Listed in the required application materials."),
            "transcript": (
                "Unofficial transcripts from institutions attended",
                True,
                "Electronic transcripts are requested during application; official records come after admission.",
            ),
            "statement": (
                "Statement about goals and software engineering experience",
                True,
                "The statement should describe professional goals and experience on teams and projects.",
            ),
            "recommendations": (
                "At least three academic or industry recommendations",
                True,
                "Letters should come from people who have worked closely with the applicant recently.",
            ),
            "video_essay": (
                "Video essay; instructions in the application",
                True,
                "Listed as a required application material.",
            ),
            "coding_assessment": (
                "Online coding assessment after the application deadline",
                True,
                "Invitations follow the deadline; follow the official instructions and timing.",
            ),
            "language": (
                "Conditional language-testing policy; review the official details",
                False,
                "Testing depends on language and visa circumstances; do not infer a waiver from this snapshot.",
            ),
        },
    },
    {
        "id": "berkeley-meng-eecs-fall-2027",
        "university": "University of California, Berkeley",
        "title": "Master of Engineering in EECS",
        "degree": "MEng",
        "location": "Berkeley, CA",
        "field": "Electrical Engineering & Computer Sciences",
        "official_domain": "berkeley.edu",
        "official_url": "https://eecs.berkeley.edu/academics/graduate/industry-programs/meng/",
        "source_title": "EECS Master of Engineering · Fall 2027 admissions",
        "values": {
            "curriculum": (
                "Technical specialization, engineering leadership and a team capstone",
                False,
                "The overview combines technical study with leadership courses and a collaborative capstone.",
            ),
            "duration": (
                "One academic year · full-time",
                False,
                "The program basics specify fall and spring study on campus.",
            ),
            "deadline": (
                "January 6, 2027 · 8:59 p.m. PST",
                False,
                "The page explicitly names the Fall 2027 intake and this MEng deadline.",
            ),
            "language": (
                "Conflicting TOEFL wording on the source page; check the admissions policy",
                False,
                "The page mentions both no TOEFL minimum and an iBT minimum. Do not select a threshold automatically.",
            ),
        },
    },
]


def add_empty_facts(session: Session, program: Program):
    for key, label in FACTS:
        session.add(
            Fact(program_id=program.id, key=key, label=label, status="not_found", value=None)
        )


def seed_programs(session: Session):
    for raw in SEEDS:
        if session.get(Program, raw["id"]):
            continue
        program = Program(
            **{k: v for k, v in raw.items() if k not in {"values", "source_title"}},
            entry_year=2027,
            entry_term="fall",
        )
        session.add(program)
        session.flush()
        source = Source(
            program_id=program.id,
            url=program.official_url,
            title=raw["source_title"],
            entry_year=2027 if program.degree == "MEng" else None,
            entry_term="fall" if program.degree == "MEng" else None,
            observed_at="2026-10-17",
        )
        session.add(source)
        session.flush()
        for key, label in FACTS:
            item = raw["values"].get(key)
            reviewed = program.degree == "MEng" and key == "deadline"
            status = "reviewed" if reviewed else "needs_review" if item else "not_found"
            if program.degree == "MEng" and key == "language":
                status = "conflict"
            session.add(
                Fact(
                    program_id=program.id,
                    key=key,
                    label=label,
                    value=item[0] if item else None,
                    required=item[1] if item else False,
                    evidence_note=item[2] if item else None,
                    source_id=source.id if item else None,
                    status=status,
                    reviewed_at="2026-10-17" if reviewed else None,
                )
            )
    session.commit()
