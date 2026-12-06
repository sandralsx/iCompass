"""Evidence gates and business persistence shared by the research specialist."""

import copy
import hashlib
import re
from dataclasses import dataclass, field
from pydantic import ValidationError
from ..models import now_iso
from ..workflow_schemas import Cell, Requirement, DocumentRequirementData
from ..workflow_store import change, create, records
from ..workflow_web import normalized
from ..workflow_materials import kinds
from ..workflow_catalog import GROUPS
from .evidence_bindings import (
    VERSION as EVIDENCE_VERSION,
    criterion_binding_issue,
    requirement_binding_issue,
    document_binding_issue,
    intake_binding_issue,
    field_binding_issue,
    program_binding_issue,
    text_binding_issue,
)


def numbers(text):
    values = {float(v) for v in re.findall(r'\d+(?:\.\d+)?', str(text).replace(',', ''))}
    words = {
        'one': 1,
        'two': 2,
        'three': 3,
        'four': 4,
        'five': 5,
        'six': 6,
        'seven': 7,
        'eight': 8,
        'nine': 9,
        'ten': 10,
        'twelve': 12,
        'twenty': 20,
    }
    values.update(
        value for word, value in words.items() if re.search(r'\b' + word + r'\b', str(text), re.I)
    )
    values.update(
        value
        for word, value in {'一': 1, '两': 2, '二': 2, '三': 3, '四': 4, '五': 5}.items()
        if re.search(word + r'\s*(?:封|页|位|份)', str(text))
    )
    return values


def criterion_evidence_issue(criterion, quote):
    """Guard metadata as well as score thresholds. Unsupported means unknown."""
    numeric = numbers(quote)
    thresholds = [
        criterion.get('minimum'),
        criterion.get('maximum'),
        *(criterion.get('components') or {}).values(),
    ]
    if any(v is not None and float(v) not in numeric for v in thresholds):
        return 'criterion:unsupported_number'
    if criterion.get('scale') is not None and float(criterion['scale']) not in numeric:
        return 'criterion:unsupported_scale'
    if criterion.get('valid_months') is not None:
        periods = {int(n) for n in re.findall(r'(\d+)\s*(?:months?\b|个月|月)', quote, re.I)}
        periods.update(int(n) * 12 for n in re.findall(r'(\d+)\s*(?:years?\b|年)', quote, re.I))
        if criterion['valid_months'] not in periods:
            return 'criterion:unsupported_validity'
    if (
        criterion.get('version')
        and normalized(criterion['version']).casefold() not in normalized(quote).casefold()
    ):
        return 'criterion:unsupported_version'
    if any(
        normalized(term).casefold() not in normalized(quote).casefold()
        for term in criterion.get('accepted', [])
    ):
        return 'criterion:unsupported_accepted_value'
    return criterion_binding_issue(criterion, quote)


@dataclass
class EvidenceBundle:
    fields: dict = field(default_factory=dict)
    requirements: list = field(default_factory=list)
    documents: list = field(default_factory=list)
    intakes: list = field(default_factory=list)
    issues: list = field(default_factory=list)
    covered: set = field(default_factory=set)
    summary: str = ''

    def coverage_gaps(self):
        gaps = sorted({'cv', 'recommendations', 'transcripts'} - self.covered)
        if not {'sop', 'ps'} & self.covered:
            gaps.append('sop_or_ps')
        return gaps

    def accepted_count(self):
        return len(self.fields) + len(self.requirements) + len(self.documents)


def validate_extraction(output, pages, program, requested_years):
    bundle = EvidenceBundle(summary=str(output.get('summary', ''))[:3000])
    sources = {p['url'].rstrip('/'): p for p in pages}
    city = str(program.get('city', '')).casefold()
    known_campuses = {'vancouver', 'okanagan', 'ithaca', 'cornell tech'}
    target = next((c for c in known_campuses if c in city), None)

    def support(raw, label):
        if not isinstance(raw, dict):
            bundle.issues.append(label + ':invalid_shape')
            return None
        source = sources.get(str(raw.get('source_url', '')).rstrip('/'))
        quote = str(raw.get('quote', '')).strip()
        if not source or len(quote) < 8 or normalized(quote) not in normalized(source['text']):
            bundle.issues.append(label + ':unsupported_quote')
            return None
        mentioned = {c for c in known_campuses if c in quote.casefold()}
        if target and mentioned and (target not in mentioned or len(mentioned) > 1):
            bundle.issues.append(label + ':ambiguous_campus')
            return None
        issue = program_binding_issue(program, quote)
        if issue:
            bundle.issues.append(label + ':' + issue)
            return None
        cycle = str(raw.get('applicable_cycle') or raw.get('cycle') or '')
        years = {int(y) for y in re.findall(r'20\d{2}', cycle)}
        if requested_years and years and not years & requested_years:
            bundle.issues.append(label + ':wrong_intake')
            return None
        return source

    allowed_fields = {f for g in GROUPS.values() for f in g['fields']}
    for key, raw in output.get('fields', {}).items():
        if key not in allowed_fields or key == 'official_url':
            continue
        source = support(raw, 'field:' + key)
        if not source:
            continue
        if not numbers(str(raw.get('value', ''))) <= numbers(raw['quote']):
            bundle.issues.append('field:' + key + ':unsupported_number')
            continue
        issue = field_binding_issue(key, raw.get('value'), raw['quote'])
        if issue:
            bundle.issues.append(issue)
            continue
        field_value = raw.get('value')
        if isinstance(field_value, str) and text_binding_issue(field_value, raw['quote']):
            bundle.issues.append('field:' + key + ':text_binding')
            field_value = raw['quote']
        try:
            cell = Cell(
                value=field_value,
                status='needs_review',
                source_ids=[source['id']],
                quote=raw['quote'],
                cycle=str(raw.get('cycle', ''))[:100],
                note=str(raw.get('note', ''))[:3000],
            )
            bundle.fields[key] = cell.model_dump(mode='json')
            bundle.covered.update(kinds(key + ' ' + str(raw.get('value', ''))))
        except ValidationError:
            bundle.issues.append('field:' + key + ':invalid_schema')

    for raw in output.get('requirements', []):
        source = support(raw, 'requirement')
        if not source:
            continue
        value = {k: copy.deepcopy(v) for k, v in raw.items() if k in Requirement.model_fields}
        quote_numbers = numbers(raw['quote'])
        if not numbers(raw.get('text', '')) <= quote_numbers:
            bundle.issues.append('requirement:unsupported_number')
            continue
        safe = []
        structure_issue = requirement_binding_issue(raw)
        text_issue = text_binding_issue(raw.get('text', ''), raw['quote'])
        invalid_criteria = bool(structure_issue or text_issue)
        if structure_issue:
            bundle.issues.append(structure_issue)
            if structure_issue == 'requirement:necessity_binding':
                value['necessity'] = 'unknown'
        if text_issue:
            bundle.issues.append('requirement:' + text_issue)
            value['text'] = raw['quote']
        for criterion in raw.get('criteria', []) or []:
            if not isinstance(criterion, dict):
                invalid_criteria = True
                continue
            components = criterion.get('components') or {}
            if not isinstance(components, dict):
                bundle.issues.append('criterion:invalid_components')
                invalid_criteria = True
                continue
            try:
                issue = criterion_evidence_issue(criterion, raw['quote'])
                if issue:
                    bundle.issues.append(issue)
                    invalid_criteria = True
                    continue
            except (TypeError, ValueError):
                invalid_criteria = True
                continue
            safe.append(criterion)
        value.update(
            id=str(raw.get('id') or hashlib.sha256(raw['quote'].encode()).hexdigest()[:20]),
            source_ids=[source['id']],
            quote=raw['quote'],
            reviewed=False,
            criteria=[] if invalid_criteria else safe,
        )
        try:
            req = Requirement.model_validate(value).model_dump(mode='json')
            bundle.requirements.append(req)
            bundle.covered.update(kinds(req['title'] + ' ' + req['text']))
        except ValidationError:
            bundle.issues.append('requirement:invalid_schema')

    doc_types = {
        'SOP': 'sop',
        'PS': 'ps',
        'CV': 'cv',
        'resume': 'cv',
        'academic_letter': 'recommendations',
        'professional_letter': 'recommendations',
        'recommendations': 'recommendations',
        'transcripts': 'transcripts',
    }
    for raw in output.get('document_requirements', []):
        source = support(raw, 'document')
        if not source:
            continue
        clean = {
            k: copy.deepcopy(v) for k, v in raw.items() if k in DocumentRequirementData.model_fields
        }
        if not numbers(raw.get('prompt', '')) <= numbers(raw['quote']):
            bundle.issues.append('document:unsupported_number')
            continue
        if clean.get('limit') is not None:
            try:
                limit = float(clean['limit'])
                if not limit.is_integer() or limit not in numbers(raw['quote']):
                    raise ValueError()
                clean['limit'] = int(limit)
            except (ValueError, TypeError, OverflowError):
                bundle.issues.append('document:unsupported_limit')
                continue
        issue = document_binding_issue(raw)
        if issue:
            bundle.issues.append(issue)
            continue
        clean.update(source_ids=[source['id']], confirmed=False)
        try:
            doc = DocumentRequirementData.model_validate(clean).model_dump(mode='json')
            bundle.documents.append(doc)
            key = doc_types.get(doc['type'])
            if key:
                bundle.covered.add(key)
            else:
                bundle.covered.update(kinds(doc['title']))
        except ValidationError:
            bundle.issues.append('document:invalid_schema')
    for raw in output.get('intakes', []):
        source = support(raw, 'intake')
        if not source:
            continue
        if raw.get('year') not in numbers(raw['quote']):
            bundle.issues.append('intake:unsupported_year')
            continue
        issue = intake_binding_issue(raw)
        if issue:
            bundle.issues.append(issue)
            continue
        bundle.intakes.append({**raw, 'source_ids': [source['id']]})
    bundle.issues = list(dict.fromkeys(bundle.issues))
    return bundle


def revalidate_requirements(bundle):
    # Apply current guards to restored Research v1 bundles too. Do not reuse a
    # partially stripped AND/OR predicate as if all original conditions were known.
    for req in bundle.requirements:
        issues = [criterion_evidence_issue(c, req['quote']) for c in req.get('criteria', [])]
        issues.append(requirement_binding_issue(req))
        if any(issues):
            req['criteria'] = []
            bundle.issues.extend(issue for issue in issues if issue)
    bundle.issues = list(dict.fromkeys(bundle.issues))


def persist_bundle(
    session, program, base_revision, bundle, pages, runtime_id, complete, commit=True
):
    revalidate_requirements(bundle)
    session.refresh(program)
    if program.revision != base_revision:
        raise ValueError('研究期间项目已修改，请重新研究；未覆盖新资料。')
    if not bundle.accepted_count():
        return {
            'program_id': program.id,
            'field_count': 0,
            'requirement_count': 0,
            'document_requirement_ids': [],
            'source_ids': [p['id'] for p in pages],
        }
    metadata = {
        **program.data.get('catalog_info', {}),
        'research_runtime': 'skill-harness-v1',
        'evidence_checker_version': EVIDENCE_VERSION,
        'research_run_id': runtime_id,
        'materials_schema_version': 2,
        'materials_checked_at': now_iso() if complete else None,
    }
    updated = {
        **program.data,
        'fields': {**program.data.get('fields', {}), **bundle.fields},
        'requirements': bundle.requirements,
        'source_ids': list(
            dict.fromkeys(program.data.get('source_ids', []) + [p['id'] for p in pages])
        ),
        'research_revision': program.data.get('research_revision', 0) + 1,
        'researched_at': now_iso(),
        'catalog_info': metadata,
        'note': bundle.summary,
    }
    change(session, program, updated, base_revision, reason='agent_research')
    doc_ids = []
    existing = [
        r
        for r in records(session, 'document_requirement')
        if r.data.get('program_id') == program.id and not r.data.get('application_id')
    ]
    used = set()
    for doc in bundle.documents:
        doc = {**doc, 'program_id': program.id}
        singleton_types = {
            'SOP',
            'PS',
            'CV',
            'academic_letter',
            'professional_letter',
            'transcripts',
            'degree_certificate',
            'recommendations',
        }
        prior = next(
            (
                r
                for r in existing
                if r.id not in used
                and r.data.get('type') == doc['type']
                and (doc['type'] in singleton_types or r.data.get('title') == doc['title'])
            ),
            None,
        )
        row = (
            change(session, prior, doc, reason='agent_research')
            if prior
            else create(session, 'document_requirement', doc, reason='agent_research')
        )
        used.add(row.id)
        doc_ids.append(row.id)
    intake_ids = []
    for raw in bundle.intakes:
        prior = next(
            (
                r
                for r in records(session, 'intake')
                if r.data.get('program_id') == program.id
                and r.data.get('year') == raw.get('year')
                and r.data.get('term') == raw.get('term')
            ),
            None,
        )
        if prior:
            intake_ids.append(prior.id)
        else:
            intake_ids.append(
                create(
                    session,
                    'intake',
                    {
                        'program_id': program.id,
                        'year': raw.get('year'),
                        'term': str(raw.get('term', 'unknown')),
                        'month': raw.get('month'),
                        'label': str(raw.get('label', ''))[:120],
                        'source_ids': raw['source_ids'],
                    },
                ).id
            )
    if commit:
        session.commit()
    return {
        'program_id': program.id,
        'field_count': len(bundle.fields),
        'requirement_count': len(bundle.requirements),
        'source_ids': [p['id'] for p in pages],
        'intake_ids': intake_ids,
        'document_requirement_ids': doc_ids,
    }
