from datetime import date as CalendarDate
from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Window(Strict):
    year: int | None = Field(default=None, ge=2026, le=2100)
    term: str = Field(default="undecided", max_length=40)
    month: int | None = Field(default=None, ge=1, le=12)


class Budget(Strict):
    amount: float | None = Field(default=None, gt=0)
    currency: str = Field(default="CNY", max_length=8)
    basis: Literal["total_tuition", "annual_tuition", "total_budget", "unknown"] = "unknown"


class Preferences(Strict):
    degree: Literal["masters"] = "masters"
    fields: list[str] = Field(default_factory=list, max_length=30)
    directions: list[str] = Field(default_factory=list, max_length=30)
    undecided: bool = True
    countries: list[str] = Field(default_factory=list, max_length=30)
    excluded_countries: list[str] = Field(default_factory=list, max_length=30)
    windows: list[Window] = Field(default_factory=list, max_length=10)
    cities: list[str] = Field(default_factory=list, max_length=30)
    campus: str = Field(default="", max_length=200)
    study_mode: Literal["any", "on_campus", "online", "hybrid"] = "any"
    attendance: Literal["any", "full_time", "part_time"] = "any"
    duration_min_months: int | None = Field(default=None, ge=1, le=120)
    duration_max_months: int | None = Field(default=None, ge=1, le=120)
    structures: list[str] = Field(default_factory=list, max_length=20)
    budget: Budget = Field(default_factory=Budget)
    goals: list[str] = Field(default_factory=list, max_length=10)
    hard: list[
        Literal[
            "countries", "cities", "study_mode", "attendance", "duration", "budget", "directions"
        ]
    ] = Field(default_factory=list)
    ranking: dict = Field(default_factory=dict)
    notes: str = Field(default="", max_length=5000)
    planned_count: int | None = Field(default=None, ge=1, le=100)

    @model_validator(mode="after")
    def coherent(self):
        from .program_catalog import country_code

        self.countries = list(
            dict.fromkeys(
                country_code(c) for c in self.countries if c not in {"OTHER", "UNDECIDED"}
            )
        )
        self.excluded_countries = list(
            dict.fromkeys(country_code(c) for c in self.excluded_countries)
        )
        if set(self.countries) & set(self.excluded_countries):
            raise ValueError("同一地区不能同时包含和排除。")
        if (
            self.duration_min_months
            and self.duration_max_months
            and self.duration_min_months > self.duration_max_months
        ):
            raise ValueError("最短时长不能长于最长时长。")
        return self


class Cell(Strict):
    value: Any = None
    status: Literal[
        "not_researched", "not_found", "needs_review", "reviewed", "conflict", "not_applicable"
    ] = "not_researched"
    source_ids: list[str] = Field(default_factory=list, max_length=20)
    quote: str = Field(default="", max_length=3000)
    cycle: str = Field(default="", max_length=100)
    note: str = Field(default="", max_length=3000)


class Criterion(Strict):
    field: str = Field(max_length=120)
    minimum: float | None = None
    maximum: float | None = None
    scale: float | None = Field(default=None, gt=0)
    components: dict[str, float] = Field(default_factory=dict)
    accepted: list[str] = Field(default_factory=list)
    valid_months: int | None = Field(default=None, ge=1, le=120)
    version: str | None = None

    @model_validator(mode="after")
    def coherent_range(self):
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise ValueError("最低值不能大于最高值。")
        return self


class Requirement(Strict):
    id: str = Field(min_length=1, max_length=100)
    title: str = Field(min_length=1, max_length=300)
    category: str = Field(max_length=50)
    text: str = Field(max_length=6000)
    necessity: Literal[
        "required", "recommended", "optional", "not_accepted", "conditional", "unknown"
    ] = "unknown"
    operator: Literal["AND", "OR"] = "AND"
    criteria: list[Criterion] = Field(default_factory=list, max_length=30)
    applicable_cycle: str = Field(default="", max_length=100)
    applies_to: str = Field(default="", max_length=1000)
    source_ids: list[str] = Field(default_factory=list, max_length=20)
    quote: str = Field(default="", max_length=3000)
    reviewed: bool = False


class ProgramData(Strict):
    university: str = Field(min_length=1, max_length=250)
    title: str = Field(min_length=1, max_length=300)
    degree: str = Field(default="硕士", max_length=80)
    country: str = Field(default="", max_length=100)
    city: str = Field(default="", max_length=160)
    department: str = Field(default="", max_length=250)
    official_url: str = Field(min_length=1, max_length=2000)
    official_domain: str = Field(default="", max_length=250)
    domain_status: Literal["known_official", "user_confirmed", "needs_review"] = "needs_review"
    fields: dict[str, Cell] = Field(default_factory=dict, max_length=60)
    requirements: list[Requirement] = Field(default_factory=list, max_length=100)
    manual_checks: dict[str, Cell] = Field(default_factory=dict)
    source_ids: list[str] = Field(default_factory=list, max_length=100)
    legacy_id: str | None = None
    note: str = Field(default="", max_length=3000)
    catalog_info: dict = Field(default_factory=dict)
    reference_data: dict = Field(default_factory=dict)
    research_revision: int = 0
    researched_at: str | None = None


class IntakeData(Strict):
    program_id: str
    year: int | None = Field(default=None, ge=2026, le=2100)
    term: str = Field(default="unknown", max_length=40)
    month: int | None = Field(default=None, ge=1, le=12)
    label: str = Field(default="待核对申请季", max_length=120)
    source_ids: list[str] = Field(default_factory=list)


class CandidateData(Strict):
    program_id: str
    intake_id: str | None = None
    status: Literal["candidate", "comparing", "applying", "backup", "excluded"] = "candidate"
    tags: list[str] = Field(default_factory=list, max_length=30)
    notes: str = Field(default="", max_length=5000)
    rank: int = Field(default=0, ge=0)
    reason: str = Field(default="", max_length=3000)


class ManualEvidenceCheck(Strict):
    status: Literal[
        "met", "partial", "missing", "information_needed", "not_applicable", "eligibility_risk"
    ]
    reason: str = Field(min_length=1, max_length=3000)
    evidence_ids: list[str] = Field(default_factory=list, max_length=30)
    program_revision: int
    profile_signature: str
    checked_at: str


class ApplicationTracking(Strict):
    draft_status: Literal["not_started", "preparing", "needs_input", "ready"] = "not_started"
    portal_url: str = Field(default="", max_length=2000)
    deadline: str = Field(default="", max_length=150)
    recommendations_required: int | None = Field(default=None, ge=0, le=20)
    recommendations_received: int = Field(default=0, ge=0, le=20)
    result: Literal["pending", "offer", "waitlist", "rejected"] = "pending"
    decision: Literal["undecided", "lean_accept", "lean_decline", "accepted", "declined"] = (
        "undecided"
    )
    status_source: str = Field(default="用户记录", min_length=1, max_length=500)
    checked_fields: list[Literal["profile", "education", "documents", "requirements"]] = Field(
        default_factory=list, max_length=4
    )
    selected_document_ids: list[str] = Field(default_factory=list, max_length=30)
    completed_requirements: list[str] = Field(default_factory=list, max_length=150)

    @model_validator(mode="after")
    def validate_received(self):
        if (
            self.recommendations_required is not None
            and self.recommendations_received > self.recommendations_required
        ):
            raise ValueError("已收推荐信数量不能超过所需数量。")
        return self


class InterviewData(Strict):
    application_id: str | None = None
    question: str = Field(min_length=1, max_length=3000)
    source_type: Literal["official", "applicant", "practice"] = "practice"
    source_url: str = Field(default="", max_length=2000)
    cycle: str = Field(default="", max_length=120)
    answer: str = Field(default="", max_length=30000)
    notes: str = Field(default="", max_length=5000)
    seconds: int = Field(default=90, ge=15, le=1800)

    @model_validator(mode="after")
    def official_source_required(self):
        if self.source_type == "official" and not self.source_url:
            raise ValueError("官方题目需提供原始来源链接。")
        return self


class ApplicationData(Strict):
    program_id: str
    intake_id: str | None = None
    status: Literal["preparing", "submitted", "withdrawn", "backup"] = "preparing"
    priority: int = Field(default=1, ge=1, le=1000)
    reason: str = Field(default="", max_length=3000)
    notes: str = Field(default="", max_length=5000)
    archived: bool = False
    manual_checks: dict[str, ManualEvidenceCheck] = Field(default_factory=dict)
    tracking: ApplicationTracking = Field(default_factory=ApplicationTracking)


class TaskData(Strict):
    title: str = Field(min_length=1, max_length=300)
    application_ids: list[str] = Field(default_factory=list, max_length=100)
    origin_key: str | None = None
    requirement_refs: list[dict] = Field(default_factory=list, max_length=100)
    dependencies: list[str] = Field(default_factory=list, max_length=100)
    priority: Literal["high", "normal", "low"] = "normal"
    official_due: str | None = Field(default=None, max_length=120)
    official_timezone: str | None = Field(default=None, max_length=100)
    suggested_date: CalendarDate | None = None
    user_date: CalendarDate | None = None
    status: Literal["todo", "doing", "done", "blocked", "archived"] = "todo"
    notes: str = Field(default="", max_length=5000)
    user_edited: bool = False
    stale: bool = False
    stale_reason: str = ""


class ExperienceData(Strict):
    archived: bool = False
    title: str = Field(min_length=1, max_length=300)
    type: str = Field(default="project", max_length=50)
    organization: str = Field(default="", max_length=200)
    start: str = Field(default="", max_length=40)
    end: str = Field(default="", max_length=40)
    role: str = Field(default="", max_length=300)
    description: str = Field(default="", max_length=12000)
    contribution: str = Field(default="", max_length=6000)
    team_result: str = Field(default="", max_length=6000)
    source: dict = Field(default_factory=dict)
    confirmed: bool = False
    uses: list[str] = Field(default_factory=lambda: ["advisor", "writing"])


class ExamData(Strict):
    type: str = Field(max_length=40)
    category: Literal["language", "graduate"]
    status: Literal[
        "not_provided", "unknown", "none", "preparing", "booked", "awaiting_result", "has_value"
    ] = "not_provided"
    version: str = Field(default="", max_length=100)
    scale: float | None = Field(default=None, gt=0)
    total: float | None = Field(default=None, ge=0)
    components: dict[str, float | None] = Field(default_factory=dict)
    date: CalendarDate | None = None

    @model_validator(mode="after")
    def score(self):
        if (
            self.date is not None
            and self.status == "has_value"
            and self.date > CalendarDate.today()
        ):
            raise ValueError("已有成绩的考试日期不能在未来。")
        if self.total is not None and self.scale is not None and self.total > self.scale:
            raise ValueError("分数超过满分。")
        if self.category == "language" and self.type.upper() in {"GRE", "GMAT"}:
            raise ValueError("GRE/GMAT 属于研究生考试。")
        return self


class MaterialData(Strict):
    title: str = Field(min_length=1, max_length=300)
    situation: str = Field(default="", max_length=3000)
    role: str = Field(default="", max_length=2000)
    action: str = Field(default="", max_length=6000)
    result: str = Field(default="", max_length=3000)
    reflection: str = Field(default="", max_length=3000)
    skills: list[str] = Field(default_factory=list)
    goal_relation: str = Field(default="", max_length=3000)
    source_ids: list[str] = Field(default_factory=list)
    source_refs: list[dict] = Field(default_factory=list)
    conversation_message_id: str | None = None
    proposal_index: int | None = Field(default=None, ge=0, le=100)
    confirmed: bool = False
    hidden: bool = False
    uses: list[str] = Field(default_factory=lambda: ["advisor", "writing"])
    allowed_document_ids: list[str] = Field(default_factory=list)


class RecommenderData(Strict):
    name: str = Field(min_length=1, max_length=180)
    title: str = Field(default="", max_length=200)
    organization: str = Field(default="", max_length=250)
    email: str = Field(default="", max_length=250)
    type: Literal["academic", "professional"] = "academic"
    relationship: str = Field(default="", max_length=3000)
    duration: str = Field(default="", max_length=200)
    observations: str = Field(default="", max_length=6000)
    experience_ids: list[str] = Field(default_factory=list)
    application_ids: list[str] = Field(default_factory=list)
    contact_status: Literal["considering", "contacted", "agreed", "declined", "submitted"] = (
        "considering"
    )
    notes: str = Field(default="", max_length=3000)


class DocumentRequirementData(Strict):
    application_id: str | None = None
    program_id: str | None = None
    intake_id: str | None = None
    type: str = Field(default="SOP", max_length=40)
    title: str = Field(min_length=1, max_length=300)
    prompt: str = Field(default="", max_length=15000)
    limit: int | None = Field(default=None, ge=1, le=100000)
    unit: Literal["words", "characters", "pages", "unknown"] = "unknown"
    format: str = Field(default="", max_length=500)
    language: str = Field(default="English", max_length=40)
    necessity: str = Field(default="unknown", max_length=40)
    stage: str = Field(default="application", max_length=100)
    deadline: str | None = Field(default=None, max_length=150)
    source_ids: list[str] = Field(default_factory=list)
    confirmed: bool = False


class DocumentData(Strict):
    title: str = Field(min_length=1, max_length=300)
    type: str = Field(default="SOP", max_length=40)
    requirement_id: str | None = None
    application_id: str | None = None
    program_id: str | None = None
    intake_id: str | None = None
    recommender_id: str | None = None
    material_ids: list[str] = Field(default_factory=list)
    experience_ids: list[str] = Field(default_factory=list)
    content: str = Field(default="", max_length=150000)
    outline: str = Field(default="", max_length=40000)
    language: str = Field(default="English", max_length=40)
    stale: bool = False
    stale_reason: str = ""
    draft_status: Literal["student_draft", "for_recommender_review"] = "student_draft"


SCHEMAS = {
    "interview": InterviewData,
    "preferences": Preferences,
    "program": ProgramData,
    "intake": IntakeData,
    "candidate": CandidateData,
    "application": ApplicationData,
    "task": TaskData,
    "experience": ExperienceData,
    "exam": ExamData,
    "material": MaterialData,
    "recommender": RecommenderData,
    "document_requirement": DocumentRequirementData,
    "document": DocumentData,
}


class SaveRecord(Strict):
    kind: str
    data: dict
    revision: int | None = Field(default=None, ge=1)


class PatchRecord(Strict):
    data: dict
    revision: int = Field(ge=1)


class RunInput(Strict):
    kind: Literal[
        "parse",
        "advisor",
        "discover",
        "research",
        "recommend",
        "write",
        "contact",
        "export",
        "coordinate",
    ]
    data: dict = Field(default_factory=dict)
    request_id: str | None = Field(default=None, max_length=120)


class UploadInput(Strict):
    filename: str = Field(min_length=1, max_length=200)
    content_base64: str = Field(max_length=12000000)
    purpose: Literal["resume", "evidence", "template"] = "resume"


class PasteInput(Strict):
    title: str = Field(default="粘贴资料", max_length=200)
    text: str = Field(min_length=1, max_length=150000)
    purpose: Literal["resume", "evidence"] = "resume"
