import asyncio
import copy
import hashlib
import json
import time
from dataclasses import dataclass
from typing import Awaitable, Callable
from pydantic import BaseModel, ValidationError
from .contracts import AgentDecision, RuntimeOutcome, TaskSpec, ToolResult
from .errors import ContractViolation


class BudgetExceeded(ValueError):
    pass


@dataclass(frozen=True)
class ToolSpec:
    name: str
    arguments: type[BaseModel]
    handler: Callable[[BaseModel], Awaitable[dict]]
    description: str
    result_schema: type[BaseModel] | None = None


class ToolRegistry:
    def __init__(self, tools: list[ToolSpec]):
        self.tools = {tool.name: tool for tool in tools}
        if len(self.tools) != len(tools):
            raise ValueError('Duplicate tool registration.')

    def catalog(self, allowed):
        return [
            {
                'name': t.name,
                'description': t.description,
                'input_schema': t.arguments.model_json_schema(),
                'output_schema': t.result_schema.model_json_schema() if t.result_schema else None,
            }
            for t in self.tools.values()
            if t.name in allowed
        ]


class RuntimeHarness:
    def __init__(
        self, task: TaskSpec, tools: ToolRegistry, model, trace, checkpoint=None, restored=None
    ):
        self.task, self.tools, self.model, self.trace = task, tools, model, trace
        self.started = time.monotonic()
        self.model_calls = 0
        self.usage = {}
        self.charged_tokens = 0
        self.repetitions = {}
        self.steps = 0
        self.observation = ToolResult(ok=True)
        self.progress_token = 0
        self.checkpoint = checkpoint or (lambda state: None)
        self.pending = None
        self.pending_completed = False
        self.finished_outcome = None
        self.model_results = {}
        if restored:
            for key in (
                'model_calls',
                'usage',
                'charged_tokens',
                'repetitions',
                'steps',
                'progress_token',
                'pending',
                'pending_completed',
                'finished_outcome',
                'model_results',
            ):
                if key in restored:
                    setattr(self, key, copy.deepcopy(restored[key]))
            self.observation = ToolResult.model_validate(restored.get('observation', {'ok': True}))
            self.started -= restored.get('spent_seconds', 0)

    def snapshot(self):
        return {
            **{
                key: copy.deepcopy(getattr(self, key))
                for key in (
                    'model_calls',
                    'usage',
                    'charged_tokens',
                    'repetitions',
                    'steps',
                    'progress_token',
                    'pending',
                    'pending_completed',
                    'finished_outcome',
                    'model_results',
                )
            },
            'observation': self.observation.model_dump(mode='json'),
            'spent_seconds': time.monotonic() - self.started,
        }

    def save(self):
        self.checkpoint(self.snapshot())

    def remaining_seconds(self):
        return self.task.budget.max_seconds - (time.monotonic() - self.started)

    def check_budget(self):
        if self.remaining_seconds() <= 0:
            raise BudgetExceeded('time_budget')

    async def call_model(self, context, schema, max_tokens=4000):
        self.check_budget()
        cache_key = hashlib.sha256(
            json.dumps(
                [context, schema.model_json_schema(), max_tokens],
                sort_keys=True,
                ensure_ascii=False,
                default=str,
            ).encode()
        ).hexdigest()
        if cache_key in self.model_results:
            self.trace('model_result_reused', {'schema': schema.__name__})
            return schema.model_validate(self.model_results[cache_key]).model_dump(mode='json')
        if self.model_calls >= self.task.budget.max_model_calls:
            raise BudgetExceeded('model_call_budget')
        # Conservative UTF-8 byte estimate; actual provider token usage is recorded separately.
        estimated = len(json.dumps(context, ensure_ascii=False, default=str).encode('utf-8'))
        estimated += len(json.dumps(schema.model_json_schema()).encode('utf-8'))
        reserve = estimated + max_tokens
        if estimated > self.task.budget.context_tokens:
            raise BudgetExceeded('context_budget')
        if self.charged_tokens + reserve > self.task.budget.total_tokens:
            raise BudgetExceeded('token_budget')
        self.charged_tokens += reserve
        self.model_calls += 1
        self.save()  # Reserve budget before an external call; an uncertain call may have been billed.
        self.trace(
            'model_started',
            {
                'call': self.model_calls,
                'schema': schema.__name__,
                'estimated_input_tokens': estimated,
                'max_output_tokens': max_tokens,
            },
        )
        try:
            output, usage, stop = await asyncio.wait_for(
                self.model(context, schema, max_tokens=max_tokens),
                timeout=max(0.01, self.remaining_seconds()),
            )
        except Exception as error:
            self.accumulate(getattr(error, 'usage', {}))
            self.save()
            self.trace(
                'model_failed', {'call': self.model_calls, 'error_type': type(error).__name__}
            )
            raise
        self.accumulate(usage)
        try:
            parsed = schema.model_validate(output).model_dump(mode='json')
        except ValueError:
            self.save()
            raise
        self.model_results[cache_key] = parsed
        self.save()
        self.trace(
            'model_completed', {'call': self.model_calls, 'usage': usage, 'stop': str(stop)[:80]}
        )
        return parsed

    def accumulate(self, usage):
        for key, value in usage.items():
            if isinstance(value, (int, float)):
                self.usage[key] = self.usage.get(key, 0) + value
        actual = max(
            self.usage.get('total_tokens', 0),
            self.usage.get('input_tokens', 0) + self.usage.get('output_tokens', 0),
            self.usage.get('prompt_tokens', 0) + self.usage.get('completion_tokens', 0),
        )
        if actual > self.task.budget.total_tokens:
            raise BudgetExceeded('actual_token_budget')

    async def invoke(self, name, arguments, replay=False):
        self.check_budget()
        if name not in self.task.allowed_tools or name not in self.tools.tools:
            return ToolResult(
                ok=False, error_code='tool_not_allowed', message='请选择本任务已注册的工具。'
            )
        tool = self.tools.tools[name]
        try:
            args = tool.arguments.model_validate(arguments)
        except ValidationError:
            self.trace('tool_rejected', {'tool': name, 'error_code': 'invalid_arguments'})
            return ToolResult(
                ok=False, error_code='invalid_arguments', message='工具参数不符合 Schema。'
            )
        signature = hashlib.sha256(
            json.dumps(
                [name, args.model_dump(mode='json'), self.progress_token], sort_keys=True
            ).encode()
        ).hexdigest()
        if not replay:
            self.repetitions[signature] = self.repetitions.get(signature, 0) + 1
        if self.repetitions.get(signature, 0) > 2:
            raise BudgetExceeded('repeated_action_without_progress')
        self.trace('tool_started', {'tool': name, 'arguments_digest': signature})
        self.save()
        started = time.monotonic()
        try:
            value = await asyncio.wait_for(
                tool.handler(args), timeout=max(0.01, self.remaining_seconds())
            )
            if tool.result_schema:
                value = tool.result_schema.model_validate(value).model_dump(mode='json')
            result = ToolResult(ok=True, data=value)
        except BudgetExceeded:
            raise
        except (ValueError, OSError, asyncio.TimeoutError) as error:
            # Raw network exceptions/arguments may contain sensitive contents.
            code = error.code if isinstance(error, ContractViolation) else type(error).__name__
            result = ToolResult(
                ok=False, error_code=code, message='本步骤未完成，可选择其他来源或在预算内重试。'
            )
        self.trace(
            'tool_completed',
            {
                'tool': name,
                'ok': result.ok,
                'error_code': result.error_code,
                'elapsed_ms': round((time.monotonic() - started) * 1000),
            },
        )
        return result

    async def run(self, decide, validate):
        if self.finished_outcome:
            return RuntimeOutcome.model_validate(self.finished_outcome)
        self.trace(
            'runtime_started',
            {
                'skill': self.task.skill,
                'agent': self.task.agent,
                'budget': self.task.budget.model_dump(),
            },
        )
        reason = 'step_budget'
        try:
            while self.steps < self.task.budget.max_steps or self.pending is not None:
                self.check_budget()
                replay = self.pending is not None
                if self.pending is None:
                    self.steps += 1
                    decision = AgentDecision.model_validate(await decide(self))
                    self.pending = decision.model_dump(mode='json')
                    self.save()
                decision = AgentDecision.model_validate(self.pending)
                if decision.action == 'finish':
                    verdict = validate()
                    reason = 'completion_validated' if verdict.complete else 'unresolved_evidence'
                    break
                if not self.pending_completed:
                    self.observation = await self.invoke(
                        decision.tool, decision.arguments, replay=replay
                    )
                    self.pending_completed = True
                    self.save()
                self.pending, self.pending_completed = None, False
                self.save()
        except (BudgetExceeded, asyncio.TimeoutError) as error:
            reason = str(error) if isinstance(error, BudgetExceeded) else 'time_budget'
        except ValueError as error:
            # Preserve validated earlier evidence if a later model turn fails.
            self.trace('runtime_error', {'error_type': type(error).__name__})
            reason = 'model_or_context_error'
        verdict = validate()
        status = 'succeeded' if verdict.complete else 'partial'
        self.trace(
            'runtime_stopped',
            {
                'status': status,
                'stop_reason': reason,
                'steps': self.steps,
                'model_calls': self.model_calls,
                'unresolved_count': len(verdict.issues),
                'estimated_reserved_tokens': self.charged_tokens,
                'usage': self.usage,
            },
        )
        outcome = RuntimeOutcome(
            status=status, stop_reason=reason, unresolved=verdict.issues, steps=self.steps
        )
        self.finished_outcome = outcome.model_dump(mode='json')
        self.save()
        return outcome
