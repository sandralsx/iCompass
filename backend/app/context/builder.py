import json
import re


MATERIAL_TERMS = re.compile(
    r'recommend|reference|referee|statement|letter of intent|resume|curriculum vitae|'
    r'\bCV\b|transcript|GRE|GMAT|IELTS|TOEFL|Duolingo|deadline|application|admission|'
    r'prerequisite|推荐信|成绩单|文书|雅思|托福',
    re.I,
)


def byte_estimate(value):
    """Conservative estimate, not an exact model-token measurement."""
    return len(json.dumps(value, ensure_ascii=False, default=str).encode('utf-8'))


def evidence_excerpt(text, max_bytes):
    # Keep original contiguous passages. Mark their boundaries; never synthesize quotes.
    spans = [(0, min(len(text), 500))]
    groups = [
        r'statement of purpose|letter of intent|personal statement|目的陈述|个人陈述',
        r'curriculum vitae|resume|\bCV\b|简历',
        r'recommendation|references?|referees?|推荐信',
        r'transcripts?|成绩单',
        r'IELTS|TOEFL|Duolingo|GRE|GMAT|雅思|托福',
        r'deadline|application|admission',
    ]
    matches = [list(re.finditer(pattern, text, re.I))[:2] for pattern in groups]
    # One passage per topic first: repeated navigation must not crowd out a late SOP section.
    for occurrence in range(2):
        for group in matches:
            if len(group) <= occurrence:
                continue
            match = group[occurrence]
            start, end = max(0, match.start() - 160), min(len(text), match.end() + 650)
            if not any(start >= a and end <= b for a, b in spans):
                spans.append((start, end))
    parts = []
    for start, end in spans:
        candidate = text[start:end]
        if candidate in parts:
            continue
        if (
            len(('\n[separate source passage]\n'.join(parts + [candidate])).encode('utf-8'))
            > max_bytes
        ):
            remaining = (
                max_bytes - len('\n[separate source passage]\n'.join(parts).encode('utf-8')) - 40
            )
            if remaining > 100:
                parts.append(candidate.encode('utf-8')[:remaining].decode('utf-8', errors='ignore'))
            break
        parts.append(candidate)
    return '\n[separate source passage]\n'.join(parts)


def build_research_context(base, pages, max_bytes=18000):
    """No personal history or chat is needed to research public programme requirements."""
    context = dict(base)
    context['pages'] = []
    overhead = byte_estimate({**context, 'pages': []})
    available = max_bytes - overhead - 300
    if pages and available < 700:
        raise ValueError('Task metadata exceeds the context budget.')
    allowance = max(400, available // max(1, len(pages)) - 200)
    original_bytes = 0
    for page in pages:
        original_bytes += len(page['text'].encode('utf-8'))
        context['pages'].append(
            {
                'source_id': page['id'],
                'url': page['url'],
                'title': page.get('title', '')[:160],
                'text': evidence_excerpt(page['text'], allowance),
            }
        )
    # JSON escaping and URLs can add overhead; shrink excerpts until within the envelope.
    while byte_estimate(context) > max_bytes:
        largest = max(context['pages'], key=lambda p: len(p['text']), default=None)
        if not largest or len(largest['text']) < 80:
            raise ValueError('Cannot fit essential task metadata in context.')
        largest['text'] = largest['text'][: int(len(largest['text']) * 0.8)]
    return context, {
        'strategy': 'deduplicated_source_passages',
        'source_bytes': original_bytes,
        'context_estimated_tokens': byte_estimate(context),
        'page_count': len(pages),
        'raw_evidence_retained': True,
    }
