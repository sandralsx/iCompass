"""Conservative checks for explicit policy bindings, not general entailment.

Numbers are checked separately. This module binds known quantities to subjects,
units and polarity. Ambiguous structures remain reviewable, never inferred.
"""

import re

VERSION = 'explicit-bindings-v1'
SUBJECTS = {
    'IELTS': r'\bIELTS\b|雅思',
    'TOEFL': r'\bTOEFL\b|托福',
    'GRE': r'\bGRE\b',
    'GMAT': r'\bGMAT\b',
    'gpa': r'\bGPA\b|绩点',
    'average_score': r'average (?:score|mark)|均分|平均分',
    'courses': r'courses?|先修|课程',
    'recommenders': r'references?|referees?|recommendation(?:s| letters?)?|推荐信|推荐人',
    'cv': r'\bCV\b|\bresume\b|curriculum vitae|简历',
    'sop': r'\bSOP\b|statement of purpose|目的陈述',
    'transcripts': r'transcripts?|成绩单',
}
MINIMUM = r'at least|minimum|no less than|not below|至少|最低|不低于'
MAXIMUM = r'at most|maximum|no more than|最多|最高|不超过'
NEGATIVE = r'not (?:an? )?(?:required|accepted)|(?:does?|do) not require|无需|不需要|不要求|不接受|不用提交'
WAIVER = r'waiv\w*|exempt\w*|豁免|免交'
CONDITIONAL = r'\b(?:unless|if|applicants who)\b|若|如果|对于|毕业生|在读'
UNITS = {'words': r'words?|词', 'pages': r'pages?|页', 'characters': r'characters?|字符'}
WORD_NUMBERS = {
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
}


def has(pattern, text):
    return bool(re.search(pattern, str(text), re.I))


def clauses(text):
    return re.split(r'[;；\n。]|(?<=[A-Za-z])[.!?](?:\s+|$)', str(text))


def subjects(text):
    return {name for name, pattern in SUBJECTS.items() if has(pattern, text)}


def subject_text(field, quote):
    """A subject ends at another subject or a sentence, never at a decimal dot."""
    spans = []
    for clause in clauses(quote):
        mentions = sorted(
            (m.start(), m.end(), name)
            for name, pattern in SUBJECTS.items()
            for m in re.finditer(pattern, clause, re.I)
        )
        for i, (start, end, name) in enumerate(mentions):
            if name == field:
                stop = mentions[i + 1][0] if i + 1 < len(mentions) else len(clause)
                spans.append(clause[start:stop])
    # An unlabelled "Scores remain valid..." can refer to the single named
    # subject, but cannot borrow another exam's validity in a mixed policy.
    if spans and subjects(quote) == {field}:
        spans.extend(
            c
            for c in clauses(quote)
            if not subjects(c) and has(r'\bscores?\b|\bresults?\b|\bedition\b|有效期', c)
        )
    return ' ; '.join(spans)


def criterion_binding_issue(criterion, quote):
    field = criterion.get('field', '')
    if field.startswith('materials.'):
        # Material readiness is confirmed independently by the user.
        return None
    if field in {'academic_recommenders', 'professional_recommenders'}:
        field = 'recommenders'
    if field not in set(SUBJECTS) - {'cv', 'sop', 'transcripts'}:
        return 'criterion:unsupported_field'
    scope = subject_text(field, quote)
    if not scope:
        # Named courses are allowed without the literal word "courses".
        if field == 'courses' and criterion.get('accepted'):
            scope = quote
        else:
            return 'criterion:subject_mismatch'
    if field in {'IELTS', 'TOEFL', 'GRE', 'GMAT', 'gpa', 'average_score'}:
        first = re.search(r'\d+(?:\.\d+)?', scope)
        threshold = criterion.get('minimum')
        if threshold is None:
            threshold = criterion.get('maximum')
        if threshold is not None and (not first or float(first.group()) != float(threshold)):
            return 'criterion:threshold_binding'
        if criterion.get('minimum') is not None and has(MAXIMUM, scope):
            return 'criterion:comparison_direction'
        if criterion.get('maximum') is not None and has(MINIMUM, scope):
            return 'criterion:comparison_direction'
    for part, value in (criterion.get('components') or {}).items():
        aliases = {
            'writing': 'writing|写作',
            'reading': 'reading|阅读',
            'listening': 'listening|听力',
            'speaking': 'speaking|口语',
        }
        name = aliases.get(part)
        if not name:
            return 'criterion:unsupported_component'
        match = re.search(r'(?:' + name + r')[^\d;；]{0,30}(\d+(?:\.\d+)?)', scope, re.I)
        if not match or float(match[1]) != float(value):
            return 'criterion:component_binding'
    if criterion.get('valid_months') is not None:
        periods = {int(n) for n in re.findall(r'(\d+)\s*(?:months?\b|个月|月)', scope, re.I)}
        periods.update(int(n) * 12 for n in re.findall(r'(\d+)\s*(?:years?\b|年)', scope, re.I))
        if criterion['valid_months'] not in periods:
            return 'criterion:validity_binding'
    if criterion.get('version'):
        version = re.escape(criterion['version'])
        if not has(version, scope) or has(version + r'.{0,35}(?:' + NEGATIVE + ')', scope):
            return 'criterion:unsupported_version'
    for term in criterion.get('accepted', []):
        if any(has(re.escape(term), c) and has(NEGATIVE, c) for c in clauses(scope)):
            return 'criterion:unsupported_accepted_value'
    return None


def requirement_binding_issue(req):
    quote = req.get('quote', '')
    necessity = req.get('necessity')
    if (
        necessity in {'not_accepted', 'optional', 'recommended'}
        and not has(NEGATIVE, quote)
        and has(r'\brequired\b|\bmust\b|必须|必交', quote)
    ):
        return 'requirement:necessity_binding'
    if necessity == 'required' and has(NEGATIVE, quote) and not has(CONDITIONAL, quote):
        # Mixed subject policies are ambiguous, and must not become a global rule.
        return 'requirement:necessity_binding'
    if necessity == 'required' and has(CONDITIONAL, quote) and not req.get('applies_to'):
        return 'requirement:applicability_binding'
    if len(req.get('criteria', [])) > 1:
        either = has(r'\bor\b|或者|或', quote)
        both = has(r'\band\b|以及|且', quote)
        if (either and req.get('operator', 'AND') != 'OR') or (
            both and not either and req.get('operator') == 'OR'
        ):
            return 'requirement:operator_binding'
        if either and both:
            return 'requirement:ambiguous_logic'
    years = set(re.findall(r'20\d{2}', str(req.get('applicable_cycle', ''))))
    if years and not years <= set(re.findall(r'20\d{2}', quote)):
        return 'requirement:cycle_binding'
    return None


def text_binding_issue(text, quote, *, allow_background=False):
    named = subjects(text)
    evidence_names = subjects(quote)
    if not allow_background and not named <= evidence_names:
        return 'unsupported_binding'
    if allow_background:
        # A comparison may discuss the supplied personal background as well as
        # public policy. Only shared policy subjects can contradict these quotes.
        named &= evidence_names
    # Check each named subject independently so another policy cannot negate it.
    for name in named:
        claim = subject_text(name, text)
        evidence = subject_text(name, quote)
        if not allow_background and name in {
            'IELTS',
            'TOEFL',
            'GRE',
            'GMAT',
            'gpa',
            'average_score',
        }:
            claimed = re.search(r'\d+(?:\.\d+)?', claim)
            sourced = re.search(r'\d+(?:\.\d+)?', evidence)
            if claimed and (not sourced or float(claimed.group()) != float(sourced.group())):
                return 'unsupported_binding'
        if has(NEGATIVE, claim) != has(NEGATIVE, evidence):
            return 'unsupported_polarity'
        if has(WAIVER, claim) and not has(WAIVER, evidence):
            return 'unsupported_polarity'
        if (has(MAXIMUM, claim) and has(MINIMUM, evidence)) or (
            has(MINIMUM, claim) and has(MAXIMUM, evidence)
        ):
            return 'unsupported_comparison'
    # Reference/material claims can have the quantity before the subject.
    if (has(MAXIMUM, text) and has(MINIMUM, quote)) or (has(MINIMUM, text) and has(MAXIMUM, quote)):
        return 'unsupported_comparison'
    return None


def document_binding_issue(raw):
    quote = raw.get('quote', '')
    from ..workflow_materials import kinds

    if requirement_binding_issue(raw):
        return 'document:necessity_binding'
    if text_binding_issue(raw.get('prompt', ''), quote):
        return 'document:text_binding'

    typ = {
        'SOP': 'sop',
        'PS': 'ps',
        'CV': 'cv',
        'resume': 'cv',
        'academic_letter': 'recommendations',
        'professional_letter': 'recommendations',
        'recommendations': 'recommendations',
        'transcripts': 'transcripts',
    }.get(raw.get('type'))
    if typ and typ not in kinds(quote):
        return 'document:type_binding'
    if raw.get('limit') is not None:
        unit = UNITS.get(raw.get('unit'))
        if not unit:
            return 'document:unit_binding'
        values = {float(n) for n in re.findall(r'(\d+(?:\.\d+)?)\s*(?:' + unit + ')', quote, re.I)}
        values.update(
            n
            for word, n in WORD_NUMBERS.items()
            if has(r'\b' + word + r'\s+(?:' + unit + ')', quote)
        )
        if float(raw['limit']) not in values:
            return 'document:unit_binding'
    if raw.get('deadline') and str(raw['deadline']).casefold() not in quote.casefold():
        return 'document:deadline_binding'
    return None


def intake_binding_issue(raw):
    patterns = {
        'fall': r'\bfall\b|\bautumn\b|秋',
        'spring': r'\bspring\b|春',
        'summer': r'\bsummer\b|夏',
        'winter': r'\bwinter\b|冬',
    }
    term = raw.get('term', 'unknown')
    if term in patterns and not has(patterns[term], raw.get('quote', '')):
        return 'intake:term_binding'
    return None


def field_binding_issue(key, value, quote):
    if not isinstance(value, dict):
        return None
    if key == 'tuition':
        currency = value.get('currency')
        aliases = {
            'USD': r'\bUSD\b|美元',
            'CAD': r'\bCAD\b|加元',
            'GBP': r'\bGBP\b|英镑',
            'CNY': r'\bCNY\b|人民币',
            'EUR': r'\bEUR\b|欧元',
            'HKD': r'\bHKD\b|港币',
        }
        if currency and not has(aliases.get(currency, r'\b' + re.escape(currency) + r'\b'), quote):
            return 'field:tuition:currency_binding'
        basis = value.get('basis')
        if basis == 'annual_tuition' and not has(r'annual|per year|每年|年度', quote):
            return 'field:tuition:basis_binding'
        if basis in {'total_tuition', 'total_budget'} and has(r'annual|per year|每年|年度', quote):
            return 'field:tuition:basis_binding'
    if key == 'duration' and value.get('months') is not None:
        periods = {int(n) for n in re.findall(r'(\d+)\s*(?:months?\b|个月|月)', quote, re.I)}
        periods.update(int(n) * 12 for n in re.findall(r'(\d+)\s*(?:years?\b|年)', quote, re.I))
        if value['months'] not in periods:
            return 'field:duration:unit_binding'
    return None


def program_binding_issue(program, quote):
    title = program.get('title', '')
    if (
        has(r'master|硕士', title)
        and has(r'\bPh\.?D\b|博士', quote)
        and not has(r'master|硕士', quote)
    ):
        return 'source_scope_mismatch'
    if (
        has(r'on[- ]campus|线下', title)
        and has(r'\bonline\b|线上', quote)
        and not has(r'on[- ]campus|线下', quote)
    ):
        return 'source_scope_mismatch'
    city = program.get('city', '').casefold().strip()
    campus = re.findall(r'\b([A-Z][a-z]+) campus\b', quote)
    if city and campus and not any(c.casefold() in city for c in campus):
        return 'ambiguous_campus'
    return None
