"""Exact quotation, ownership and numeric gates, not semantic entailment scoring."""

from pydantic import Field
from ..agent_runtime.contracts import Strict
from ..agent_runtime.errors import ContractViolation
from ..workflow_web import normalized
from .research_evidence import numbers
from .evidence_bindings import text_binding_issue, program_binding_issue


class EvidenceClaim(Strict):
    text: str = Field(min_length=1, max_length=1000)
    source_id: str
    quote: str = Field(min_length=8, max_length=1500)


def validate_claims(item, program, pages):
    allowed = set(program['research']['source_ids'])
    cited = set(item.get('source_ids', []))
    if not cited <= allowed:
        raise ContractViolation('source_scope_mismatch')
    claims = item.get('claims', [])
    if allowed and not claims:
        raise ContractViolation('missing_claims')
    if allowed and not cited:
        raise ContractViolation('source_scope_mismatch')
    campuses = {'vancouver', 'okanagan', 'ithaca', 'cornell tech'}
    target = {c for c in campuses if c in program.get('city', '').casefold()}
    verified = []
    for raw in claims:
        claim = EvidenceClaim.model_validate(raw).model_dump()
        sid = claim['source_id']
        if sid not in allowed or sid not in cited or sid not in pages:
            raise ContractViolation('source_scope_mismatch')
        page = pages[sid]
        if normalized(claim['quote']) not in normalized(page.get('text', '')):
            raise ContractViolation('unsupported_quote')
        if not numbers(claim['text']) <= numbers(claim['quote']):
            raise ContractViolation('unsupported_number')
        mentioned = {c for c in campuses if c in claim['quote'].casefold()}
        if target and mentioned and mentioned != target:
            raise ContractViolation('ambiguous_campus')
        issue = program_binding_issue(program, claim['quote']) or text_binding_issue(
            claim['text'], claim['quote']
        )
        if issue:
            raise ContractViolation(issue)
        verified.append(
            {**claim, 'source_url': page['url'], 'verification': 'quote_and_numeric_checks'}
        )
    # Free-form reasoning must not contradict its own quoted policy. This is
    # a bounded contradiction check, not a claim of full semantic validation.
    if item.get('reason') and verified:
        issue = text_binding_issue(
            item['reason'], ' '.join(c['quote'] for c in verified), allow_background=True
        )
        if issue:
            raise ContractViolation(issue)
    return verified
