"""Provider-facing evidence contracts: no workspace IDs or arbitrary write fields."""

from typing import Any, Literal
from pydantic import Field
from ..agent_runtime.contracts import Strict
from ..workflow_schemas import Criterion


Necessity = Literal['required', 'recommended', 'optional', 'not_accepted', 'conditional', 'unknown']


class SourceClaim(Strict):
    source_url: str
    quote: str = Field(min_length=8, max_length=3000)


class SourceCell(SourceClaim):
    value: Any
    cycle: str = ''
    note: str = ''


class SourceRequirement(SourceClaim):
    id: str = ''
    title: str = Field(min_length=1, max_length=300)
    category: str
    text: str = Field(max_length=6000)
    necessity: Necessity = 'unknown'
    operator: Literal['AND', 'OR'] = 'AND'
    criteria: list[Criterion] = Field(default_factory=list)
    applicable_cycle: str = ''
    applies_to: str = ''


class SourceDocument(SourceClaim):
    type: str = Field(max_length=40)
    title: str = Field(min_length=1, max_length=300)
    prompt: str = Field(default='', max_length=15000)
    limit: int | None = Field(default=None, ge=1, le=100000)
    unit: Literal['words', 'characters', 'pages', 'unknown'] = 'unknown'
    format: str = ''
    language: str = ''
    necessity: Necessity = 'unknown'
    stage: str = 'application'
    deadline: str | None = None


class SourceIntake(SourceClaim):
    year: int = Field(ge=2000, le=2100)
    term: Literal['fall', 'spring', 'summer', 'winter', 'unknown'] = 'unknown'
    month: int | None = Field(default=None, ge=1, le=12)
    label: str = ''


class ResearchExtractionOutput(Strict):
    fields: dict[str, SourceCell] = Field(default_factory=dict)
    requirements: list[SourceRequirement] = Field(default_factory=list, max_length=80)
    document_requirements: list[SourceDocument] = Field(default_factory=list, max_length=30)
    intakes: list[SourceIntake] = Field(default_factory=list, max_length=10)
    summary: str = Field(default='', max_length=3000)
