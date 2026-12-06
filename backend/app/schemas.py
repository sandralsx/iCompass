from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator

MaterialStatus = Literal["unknown", "not_started", "preparing", "ready"]
ApplicationStatus = Literal["researching", "preparing", "submitted", "decision_received"]
FactStatus = Literal["needs_review", "reviewed", "conflict", "not_found"]


class ProfileInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    display_name: str = Field(default="", max_length=100)
    undergraduate_major: str = Field(default="", max_length=160)
    interests: str = Field(default="", max_length=1000)
    gpa: float | None = Field(default=None, ge=0, le=100)
    gpa_scale: float = Field(default=4.0, gt=0, le=100)
    toefl: int | None = Field(default=None, ge=0, le=120)
    ielts: float | None = Field(default=None, ge=0, le=9)
    resume: MaterialStatus = "unknown"
    transcript: MaterialStatus = "unknown"
    statement: MaterialStatus = "unknown"
    recommendations: MaterialStatus = "unknown"
    video_essay: MaterialStatus = "unknown"
    coding_assessment: MaterialStatus = "unknown"

    @model_validator(mode="after")
    def check_gpa(self):
        if self.gpa is not None and self.gpa > self.gpa_scale:
            raise ValueError("GPA cannot exceed its scale.")
        return self


class ProgramInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    university: str = Field(min_length=1, max_length=180)
    title: str = Field(min_length=1, max_length=200)
    degree: str = Field(min_length=1, max_length=40)
    location: str = Field(default="", max_length=160)
    field: str = Field(default="", max_length=120)
    entry_year: int = Field(ge=2020, le=2100)
    entry_term: Literal["fall", "spring", "summer", "winter"] = "fall"
    official_url: HttpUrl


class ApplicationInput(BaseModel):
    program_id: str


class ApplicationPatch(BaseModel):
    status: ApplicationStatus


class TaskInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=240)


class TaskPatch(BaseModel):
    completed: bool


class FactPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    value: str | None = Field(default=None, max_length=2000)
    status: FactStatus
    required: bool = False
    source_url: HttpUrl | None = None
    source_entry_year: int | None = Field(default=None, ge=2020, le=2100)
    source_entry_term: Literal["fall", "spring", "summer", "winter"] | None = None
    evidence_note: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def consistent_status(self):
        if self.status == "reviewed" and (
            not self.value or not self.source_url or not self.evidence_note
        ):
            raise ValueError(
                "Reviewed information needs a value, official source and evidence note."
            )
        if self.status == "not_found" and self.value:
            raise ValueError("A not-found field cannot contain a factual value.")
        return self
