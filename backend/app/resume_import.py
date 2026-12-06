"""Normalize resume proposals at the import boundary, without inferring facts."""

import json
import math
import re

NUMERIC_PATHS = {
    'education.gpa.value',
    'education.gpa.scale',
    'education.average_score.value',
    'education.average_score.scale',
    'language.IELTS',
    'language.TOEFL',
    'standardized_test.GRE',
    'standardized_test.GMAT',
}
EXPERIENCE_TEXT = (
    'title',
    'organization',
    'start',
    'end',
    'role',
    'description',
    'contribution',
    'team_result',
)


def normalize_resume_field(path, value):
    if path in NUMERIC_PATHS:
        if value is None or isinstance(value, str) and not value.strip():
            return None
        if isinstance(value, (int, float, str)) and not isinstance(value, bool):
            try:
                number = float(value)
                if math.isfinite(number):
                    return int(number) if number.is_integer() else number
            except ValueError:
                pass
    if path == 'education.courses':
        if isinstance(value, str):
            try:
                parsed = json.loads(value)
                if isinstance(parsed, list):
                    value = parsed
            except ValueError:
                pass
        if isinstance(value, str):
            value = re.split(r'[,，、;；\n]+', value)
        if isinstance(value, list):
            return list(
                dict.fromkeys(
                    ' '.join(v.split()) for v in value if isinstance(v, str) and v.strip()
                )
            )
    return ' '.join(value.split()) if isinstance(value, str) else value


def resume_field_conflict(path, current, incoming):
    old = normalize_resume_field(path, current)
    new = normalize_resume_field(path, incoming)
    if path == 'education.courses' and isinstance(old, list) and isinstance(new, list):
        old, new = sorted(old), sorted(new)
    different = old != new or isinstance(old, bool) != isinstance(new, bool)
    return old not in (None, '', []) and different


def blank_new_experience(item):
    data = item.get('data', {})
    return (
        item.get('kind') == 'experience'
        and not item.get('id')
        and isinstance(data, dict)
        and not data.get('source')
        and all(
            data.get(key) is None or isinstance(data.get(key), str) and not data[key].strip()
            for key in EXPERIENCE_TEXT
        )
    )


def experience_proposal(item):
    from .workflow_schemas import ExperienceData

    value = {k: v for k, v in item.items() if k in ExperienceData.model_fields}
    # Unknown optional text often arrives as JSON null. It is not a reason to
    # throw away the title and description that were actually extracted.
    for key in (*EXPERIENCE_TEXT[1:], 'type', 'uses'):
        if value.get(key) is None:
            value.pop(key, None)
    if isinstance(value.get('title'), str):
        value['title'] = value['title'].strip()
    return ExperienceData.model_validate(value).model_dump(mode='json')


def resume_experiences(items, pages, file_id):
    from pydantic import ValidationError
    from .workflow_files import locate

    accepted, rejected = [], []
    for index, item in enumerate(items):
        try:
            value = dict(item)
            quote = value.pop('quote', '')
            value.update(source={'file_id': file_id, **locate(pages, quote or '')}, confirmed=False)
            accepted.append(experience_proposal(value))
        except (ValidationError, TypeError, ValueError):
            rejected.append(
                f'第 {index + 1} 段经历的字段格式不完整，未自动填入，请核对原文后补充。'
            )
    return accepted, rejected


def has_experience_section(pages):
    headings = (
        r'项目(?:经[历验]|实践)|科研经历|研究经历|学术科研|实习经历|工作经[历验]|'
        r'校园经历|社会实践|竞赛经历|志愿经历|projects?(?:\s+experience)?|'
        r'(?:work|research|professional|internship|project|leadership|volunteer)\s+experience|'
        r'(?:research\s*(?:&|and)\s*project)\s+experience|experience|internships?'
    )
    return any(
        re.search(rf'^\s*(?:{headings})\s*[:：]?\s*$', page['text'], re.M | re.I) for page in pages
    )


def merge_resume_experiences(first, reviewed):
    """Keep first-pass entries if review omits them; merge only exact normalized identities."""
    merged = list(first)
    positions = {
        tuple(
            ' '.join(str(item.get(key, '')).split()).casefold() for key in ('title', 'organization')
        ): i
        for i, item in enumerate(merged)
    }
    for item in reviewed:
        key = tuple(
            ' '.join(str(item.get(field, '')).split()).casefold()
            for field in ('title', 'organization')
        )
        if key not in positions:
            positions[key] = len(merged)
            merged.append(item)
        else:
            index = positions[key]
            prior = merged[index]
            merged[index] = {
                **prior,
                **{field: value for field, value in item.items() if value and not prior.get(field)},
            }
    return merged
