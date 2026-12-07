"""Per-request and per-run interface language; business field values stay unchanged."""

from contextvars import ContextVar

current_language = ContextVar('icompass_interface_language', default='zh-CN')


def normalize_language(value):
    return 'en' if value == 'en' else 'zh-CN'


def model_system(base):
    if current_language.get() != 'en':
        return base
    return base + (
        '\nThe interface language is English. Use English for user-facing replies, questions, '
        'explanations and newly generated narrative fields by default, even when earlier '
        'conversation history uses Chinese. Honor an explicit request for another output or '
        'document language. Preserve original source quotations, user-provided text, factual '
        'proper names, schema keys, identifiers and required enum values. Do not translate '
        'business field values or invent facts.'
    )
