from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid')


class RuntimeBudget(Strict):
    max_steps: int = Field(default=14, ge=1, le=30)
    max_model_calls: int = Field(default=9, ge=1, le=20)
    max_pages: int = Field(default=7, ge=1, le=12)
    max_seconds: int = Field(default=300, ge=10, le=390)
    context_tokens: int = Field(default=24000, ge=2000, le=96000)
    total_tokens: int = Field(default=140000, ge=5000, le=300000)


class TaskSpec(Strict):
    run_id: str
    agent: Literal['research', 'selection', 'application', 'writing'] = 'research'
    skill: Literal[
        'research-program', 'compare-programs', 'prepare-application', 'write-document'
    ] = 'research-program'
    program_id: str = ''
    goal: str
    allowed_tools: list[str]
    budget: RuntimeBudget = Field(default_factory=RuntimeBudget)


class AgentDecision(Strict):
    action: Literal['tool', 'finish']
    tool: str | None = None
    arguments: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode='after')
    def shape(self):
        if self.action == 'tool' and not self.tool:
            raise ValueError('A tool action must name a registered tool.')
        if self.action == 'finish' and (self.tool or self.arguments):
            raise ValueError('A finish decision cannot execute tools.')
        return self


class ValidationResult(Strict):
    complete: bool
    issues: list[str] = Field(default_factory=list)


class ToolResult(Strict):
    ok: bool
    data: dict[str, Any] = Field(default_factory=dict)
    error_code: str | None = None
    message: str = ''


class RuntimeOutcome(Strict):
    status: Literal['succeeded', 'partial', 'failed']
    stop_reason: str
    unresolved: list[str] = Field(default_factory=list)
    steps: int


class NoArguments(Strict):
    pass
