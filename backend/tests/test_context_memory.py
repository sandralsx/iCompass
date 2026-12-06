"""Phase 2 failure boundaries, continuity and real API isolation, using only fake models."""

import asyncio
import copy
import json

import pytest

from app.context.builder import byte_estimate
from app.context.conversation import ConversationDigest, fit_context, prepare_conversation
from app.workflow_ai import AdvisorOutput, WritingOutput
from app.database import Base, make_database
from app.workflow_store import create
from .test_workflow import client as client, state, add, patch, operation, set_profile, runs


def history(count):
    return [
        {
            'id': str(i),
            'data': {
                'role': 'user' if i % 2 == 0 else 'assistant',
                'content': 'I want a research degree.'
                if i % 2 == 0
                else 'Let us discuss your plans.',
                'questions': [],
            },
        }
        for i in range(count)
    ]


def test_compaction_keeps_grounded_goals_questions_and_latest_turn():
    messages = history(35)
    messages[1]['data']['questions'] = ['Which subject do you prefer?']
    messages[-1]['data']['content'] = 'Current request ' + '字' * 13000
    calls = []
    events = []

    async def model(context, schema, **kwargs):
        assert schema is ConversationDigest
        calls.append(context)
        return (
            {
                'items': [
                    {'kind': 'goal', 'message_id': '0', 'quote': 'I want a research degree.'},
                    {
                        'kind': 'open_question',
                        'message_id': '1',
                        'quote': 'Which subject do you prefer?',
                    },
                    {'kind': 'decision', 'message_id': 'foreign', 'quote': 'A made up decision'},
                    {'kind': 'goal', 'message_id': '2', 'quote': 'Unsupported GPA 4.0'},
                ]
            },
            {'input_tokens': 123},
            'stop',
        )

    context, memory, usage = asyncio.run(
        prepare_conversation(
            {'confirmed_background': {'IELTS': 7}},
            messages,
            None,
            role='advisor',
            model=model,
            trace=lambda *e: events.append(e),
        )
    )
    context, stats = fit_context(context, AdvisorOutput)
    assert len(calls) == 1 and usage['input_tokens'] == 123
    assert [x['message_id'] for x in memory['items']] == ['0', '1']
    assert context['messages'][-1]['content'] == messages[-1]['data']['content']
    assert stats['input_estimate'] <= stats['input_limit']
    assert len(messages) == 35 and events[0][0] == 'memory_compacted'


def test_latest_records_replace_old_digest_and_old_history():
    messages = history(20)
    messages[0]['data']['content'] = 'Old IELTS 6.5'
    events = []

    async def forbidden(*args, **kwargs):
        raise AssertionError('A profile change must not re-summarize obsolete history')

    stored = {
        'version': 1,
        'facts_signature': 'old-profile',
        'covered_through': '4',
        'items': [{'kind': 'goal', 'message_id': '0', 'quote': 'Old IELTS 6.5'}],
    }
    context, memory, _ = asyncio.run(
        prepare_conversation(
            {'confirmed_background': {'IELTS': 7}},
            messages,
            stored,
            role='advisor',
            model=forbidden,
            trace=lambda *e: events.append(e),
        )
    )
    assert context['confirmed_background']['IELTS'] == 7
    assert context['conversation_memory'] == ''
    assert [m['id'] for m in context['messages']] == ['19']
    assert '6.5' not in json.dumps(context)
    assert events[0][0] == 'memory_reset' and not memory['items']


def test_failed_summary_falls_back_without_losing_source_or_usage():
    class FormatError(ValueError):
        usage = {'input_tokens': 20}

    async def fail(*args, **kwargs):
        raise FormatError('Mock failure')

    messages = history(30)
    original = copy.deepcopy(messages)
    events = []
    context, memory, usage = asyncio.run(
        prepare_conversation(
            {}, messages, None, role='teacher', model=fail, trace=lambda *e: events.append(e)
        )
    )
    assert memory['strategy'] == 'extractive_fallback'
    assert context['messages'][-1]['id'] == '29' and memory['items']
    assert messages == original and usage['input_tokens'] == 20
    assert events[0][0] == 'memory_fallback'


def test_budget_never_silently_cuts_selected_writing_or_current_request():
    required = {
        'document': {'content': 'A' * 100000},
        'selection': 'A' * 100,
        'instructions': 'Keep the ending',
        'permitted_materials': [],
    }
    original = copy.deepcopy(required)
    with pytest.raises(ValueError, match='未截断'):
        fit_context(required, WritingOutput, output_tokens=11000)
    assert required == original
    chat = {
        'messages': [{'content': 'old' * 10000}, {'content': '最新问题' * 3000}],
        'confirmed_background': {'IELTS': 7},
        'known_programs': [{'id': str(i), 'title': 'x' * 1000} for i in range(70)],
    }
    fitted, stats = fit_context(chat, AdvisorOutput)
    assert fitted['messages'][-1] == chat['messages'][-1]
    assert fitted['confirmed_background'] == chat['confirmed_background']
    assert stats['omitted'] and byte_estimate(fitted) <= stats['input_limit']


def test_document_selection_after_fifty_unrelated_experiences_is_preserved(tmp_path):
    engine, factory = make_database('sqlite:///' + str(tmp_path / 'selected.db'))
    Base.metadata.create_all(engine)
    with factory() as session:
        for i in range(51):
            experience = create(
                session, 'experience', {'title': str(i), 'confirmed': True, 'uses': ['writing']}
            )
        doc = create(session, 'document', {'experience_ids': [experience.id], 'material_ids': []})
        context = runs.confirmed_context(session, 'teacher', {'type': 'document', 'id': doc.id})
        assert context['confirmed_experiences'][0]['id'] == experience.id
        assert len(context['confirmed_experiences']) == 51
    engine.dispose()


@pytest.mark.parametrize('role', ['advisor', 'teacher'])
def test_memory_persists_isolated_and_draft_patch_cannot_inject_it(client, monkeypatch, role):
    state(client)
    contexts = []

    async def fake(context, schema, **kwargs):
        if schema is ConversationDigest:
            user = next((m for m in context['messages'] if m['role'] == 'user'), None)
            return (
                {
                    'items': (
                        [{'kind': 'goal', 'message_id': user['id'], 'quote': user['content']}]
                        if user
                        else context['previous']
                    )
                },
                {'input_tokens': 3},
                'stop',
            )
        contexts.append(copy.deepcopy(context))
        result = {'questions': [], 'memory_summary': 'Legacy display summary'}
        result.update(
            {'reply': 'A reply', 'actions': [], 'sources': [], 'directions': []}
            if role == 'advisor'
            else {'content': '', 'feedback': 'A reply', 'material_proposals': []}
        )
        return result, {'input_tokens': 5}, 'stop'

    monkeypatch.setattr(runs, 'model_json', fake)
    conv = add(client, 'conversation', {'role': role, 'scope': {'type': 'workspace'}})
    for i in range(11):
        job = operation(
            client, 'advisor', {'conversation_id': conv['id'], 'text': f'Research goal number {i}'}
        )
        assert job['status'] == 'succeeded', job
    saved = next(c for c in state(client)['records']['conversation'] if c['id'] == conv['id'])
    memory = saved['data']['context_memory']
    assert memory['items'] and memory['covered_through']
    assert job['usage']['input_tokens'] == 8
    trace = client.get('/api/v1/workflow/runs/' + job['id'] + '/trace').json()
    assert {'memory_compacted', 'context_prepared'} <= {e['event'] for e in trace['events']}
    assert 'Research goal number' not in json.dumps(trace)
    reused = operation(
        client, 'advisor', {'conversation_id': conv['id'], 'text': 'Continue the current plan'}
    )
    assert reused['status'] == 'succeeded' and reused['usage']['input_tokens'] == 5
    assert contexts[-1]['conversation_memory']['items']
    saved = next(c for c in state(client)['records']['conversation'] if c['id'] == conv['id'])
    changed = patch(
        client,
        saved,
        {'draft': 'Unsent draft', 'context_memory': {'forged': True}, 'summary': 'Injected'},
    ).json()
    assert changed['data']['context_memory'] == memory
    assert changed['data']['summary'] == 'Legacy display summary'
    new = add(
        client,
        'conversation',
        {'role': role, 'scope': {'type': 'workspace'}, 'context_memory': memory},
    )
    operation(client, 'advisor', {'conversation_id': new['id'], 'text': 'Separate topic'})
    assert contexts[-1]['conversation_memory'] == ''
    assert [m['content'] for m in contexts[-1]['messages']] == ['Separate topic']
    set_profile(client, {'language': {'IELTS': 7, 'IELTS_status': 'has_value'}})
    job = operation(
        client, 'advisor', {'conversation_id': conv['id'], 'text': 'Use my latest score'}
    )
    assert job['status'] == 'succeeded'
    assert contexts[-1]['confirmed_background']['language']['IELTS'] == 7
    assert contexts[-1]['conversation_memory'] == ''
    assert [m['content'] for m in contexts[-1]['messages']] == ['Use my latest score']
    assert (
        next(c for c in state(client)['records']['conversation'] if c['id'] == conv['id'])['data'][
            'draft'
        ]
        == ''
    )


def test_failed_answer_does_not_advance_memory_boundary(client, monkeypatch):
    state(client)

    async def fake(context, schema, **kwargs):
        if schema is ConversationDigest:
            first = context['messages'][0]
            return (
                {'items': [{'kind': 'goal', 'message_id': first['id'], 'quote': first['content']}]},
                {'input_tokens': 3},
                'stop',
            )
        if context['messages'][-1]['content'] == 'FAIL FINAL':
            raise ValueError('Isolated final-answer failure')
        return (
            {'reply': 'A reply', 'questions': [], 'directions': [], 'sources': [], 'actions': []},
            {},
            'stop',
        )

    monkeypatch.setattr(runs, 'model_json', fake)
    conv = add(client, 'conversation', {'role': 'advisor', 'scope': {'type': 'workspace'}})
    for i in range(10):
        assert (
            operation(
                client,
                'advisor',
                {'conversation_id': conv['id'], 'text': f'Current research goal {i}'},
            )['status']
            == 'succeeded'
        )
    before = next(c for c in state(client)['records']['conversation'] if c['id'] == conv['id'])[
        'data'
    ]['context_memory']
    failed = operation(client, 'advisor', {'conversation_id': conv['id'], 'text': 'FAIL FINAL'})
    after = next(c for c in state(client)['records']['conversation'] if c['id'] == conv['id'])[
        'data'
    ]['context_memory']
    assert failed['status'] == 'failed' and failed['usage']['input_tokens'] == 3
    assert before == after and not after.get('covered_through')
