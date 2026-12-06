"""Regression tests for the user's simplified discovery and application workspace."""

import pytest
from .test_advisor_selection import client as client, post, state, add, run, output, thread
from app import workflow_runs as runs


def test_requested_twenty_uses_the_same_filtered_population_without_web(client, monkeypatch):
    catalog = client.app.state.catalog
    for i in range(125):
        catalog.put_reference(
            'program-count-' + str(i),
            'program',
            {
                'id': 'count-' + str(i),
                'title': 'Master of Computer Science ' + str(i),
                'university': 'Directory University ' + str(i),
                'country': 'US',
                'source_url': 'https://www.compassedu.hk/majr_' + str(i + 70000),
                'imported_at': '2026-10-20',
            },
        )
    pref = state(client)['records']['preferences'][0]
    client.patch(
        '/api/v1/workflow/records/' + pref['id'],
        json={
            'revision': pref['revision'],
            'data': {'countries': ['US'], 'directions': ['计算机科学']},
        },
    ).raise_for_status()
    before = client.get('/api/v1/workflow/catalog/programs?reference_limit=2000').json()['programs']
    assert len(before) > 100

    async def forbidden(*args, **kwargs):
        raise AssertionError('Known matching directory rows must not trigger network discovery')

    monkeypatch.setattr(runs, 'live_discovery_operation', forbidden)
    result = run(client, 'discover', {'strategy': 'hybrid', 'include_references': True, 'n': 20})
    assert result['status'] == 'succeeded', result
    result = result['result']
    assert result['actual_count'] == 20 and result['shortage'] == 0
    assert result['matched_count'] == len(before)
    assert [r['id'] for r in result['library_rows']] == [r['id'] for r in before[:20]]
    assert len({r['program_id'] for r in result['programs']}) == 20
    assert all(r['data']['country'] == 'US' for r in result['library_rows'])
    assert not state(client)['records'].get('candidate')
    assert any(
        r['data']['catalog_info']['verification'] == 'third_party' for r in result['library_rows']
    )


def test_school_filter_applies_before_reference_pagination(client):
    catalog = client.app.state.catalog
    for i in range(80):
        catalog.put_reference(
            'program-school-' + str(i),
            'program',
            {
                'id': 'school-' + str(i),
                'title': 'Master of Computer Science',
                'university': 'Specific University' if i >= 50 else 'Other University ' + str(i),
                'country': 'US',
                'source_url': 'https://www.compassedu.hk/majr_' + str(i + 71000),
                'imported_at': '2026-10-20',
            },
        )
    result = run(
        client,
        'discover',
        {
            'strategy': 'hybrid',
            'include_references': True,
            'n': 20,
            'university': 'Specific University',
        },
    )['result']
    # Deduplication of identical programs is intentional, regardless of directory duplicates.
    assert (
        result['actual_count'] == 1
        and result['library_rows'][0]['data']['university'] == 'Specific University'
    )


def application(client):
    p = post(
        client,
        'programs/import',
        {
            'official_url': 'https://example.edu/application',
            'university': 'Example University',
            'title': 'Master of Science',
        },
    )
    c = add(client, 'candidate', {'program_id': p['id']})
    a = post(client, 'selection/' + c['id'] + '/apply', {'selected': True})['application']
    return p, c, a


def test_remove_toggle_archives_application_and_restores_same_candidate(client):
    p, c, a = application(client)
    client.patch(
        '/api/v1/workflow/records/' + a['id'],
        json={'revision': a['revision'], 'data': {'notes': 'Keep my application work'}},
    ).raise_for_status()
    post(client, 'selection/' + c['id'] + '/remove', {})
    s = state(client)['records']
    assert next(x for x in s['candidate'] if x['id'] == c['id'])['data']['status'] == 'excluded'
    app = next(x for x in s['application'] if x['id'] == a['id'])
    assert app['data']['archived'] and app['data']['notes'] == 'Keep my application work'
    restored = add(client, 'candidate', {'program_id': p['id']})
    assert restored['id'] == c['id'] and restored['data']['status'] == 'candidate'
    assert (
        post(client, 'selection/' + c['id'] + '/apply', {'selected': True})['application']['id']
        == a['id']
    )


def test_agent_edits_real_progress_and_recommender_and_completes_material(client, monkeypatch):
    p, c, a = application(client)
    client.patch(
        '/api/v1/workflow/records/' + p['id'],
        json={
            'revision': p['revision'],
            'data': {
                'fields': {
                    'recommendations': {'value': '两封推荐信', 'status': 'needs_review'},
                    'documents': {'value': 'SOP 和 CV', 'status': 'needs_review'},
                }
            },
        },
    ).raise_for_status()
    items = client.get('/api/v1/workflow/applications/' + a['id'] + '/materials').json()['items']
    assert {r['id'] for r in items} == {'material:recommendations', 'material:sop', 'material:cv'}
    conv = add(
        client,
        'conversation',
        {'role': 'advisor', 'scope': {'type': 'planning'}, 'title': 'Application plan'},
    )
    actions = [
        {
            'name': 'update_application',
            'arguments': {
                'application_id': a['id'],
                'changes': {'status': 'submitted', 'tracking': {'result': 'offer'}},
            },
        },
        {
            'name': 'save_recommender',
            'arguments': {
                'changes': {
                    'name': '王老师',
                    'email': 'wang@example.edu',
                    'relationship': '课程教师',
                    'contact_status': 'contacted',
                }
            },
        },
        {
            'name': 'complete_requirement',
            'arguments': {
                'application_id': a['id'],
                'requirement_id': 'material:sop',
                'completed': True,
            },
        },
    ]
    seen = []

    async def fake(context, schema, **kwargs):
        seen.append(context)
        return output(actions if not context.get('tool_results') else []), {}, 'end_turn'

    monkeypatch.setattr(runs, 'model_json', fake)
    job = run(
        client,
        'advisor',
        {
            'conversation_id': conv['id'],
            'text': '请把 Example University 的 Master of Science 项目记录为已提交并收到 offer，把文书勾选为已完成；再添加王老师为推荐人，他是我的课程教师，已联系，邮箱是 wang@example.edu。',
        },
    )
    assert job['status'] == 'succeeded', job
    s = state(client)['records']
    app = next(x for x in s['application'] if x['id'] == a['id'])
    assert app['data']['status'] == 'submitted' and app['data']['tracking']['result'] == 'offer'
    assert app['data']['tracking']['completed_requirements'] == ['material:sop']
    assert s['recommender'][0]['data']['name'] == '王老师'
    assert seen[0]['application_requirements'][a['id']] == items
    message = next(x for x in s['message'] if x['id'] == job['result']['message_id'])
    assert [t['tool'] for t in message['data']['tool_results']] == [
        'update_application',
        'save_recommender',
        'complete_requirement',
    ]
    assert len(s['candidate']) == 1


@pytest.mark.parametrize(
    'text',
    ['能给我推荐几个项目吗？', '如果我提交申请，应该怎么更新进度？', '不要修改这个项目的提交状态'],
)
def test_question_or_hypothesis_does_not_authorize_model_progress_writes(client, monkeypatch, text):
    p, c, a = application(client)
    conv = thread(client)

    async def fake(context, schema, **kwargs):
        return (
            output(
                [
                    {
                        'name': 'update_application',
                        'arguments': {
                            'application_id': a['id'],
                            'changes': {'status': 'submitted'},
                        },
                    }
                ]
            ),
            {},
            'end_turn',
        )

    monkeypatch.setattr(runs, 'model_json', fake)

    async def no_discovery(*args, **kwargs):
        return {'programs': [], 'actual_count': 0}, {}, 'test'

    monkeypatch.setattr(runs, 'discovery_operation', no_discovery)
    run(client, 'advisor', {'conversation_id': conv['id'], 'text': text})
    assert (
        next(x for x in state(client)['records']['application'] if x['id'] == a['id'])['data'][
            'status'
        ]
        == 'preparing'
    )


def test_agent_cannot_complete_foreign_requirement_or_write_extra_application_fields(
    client, monkeypatch
):
    p, c, a = application(client)
    conv = thread(client)
    actions = [
        {
            'name': 'complete_requirement',
            'arguments': {
                'application_id': a['id'],
                'requirement_id': 'invented',
                'completed': True,
            },
        },
        {
            'name': 'update_application',
            'arguments': {
                'application_id': a['id'],
                'changes': {'program_id': 'invented', 'status': 'submitted'},
            },
        },
    ]

    async def fake(context, schema, **kwargs):
        return output(actions), {}, 'end_turn'

    monkeypatch.setattr(runs, 'model_json', fake)
    run(
        client,
        'advisor',
        {'conversation_id': conv['id'], 'text': '请把这个项目状态改成已提交，并勾选材料完成'},
    )
    current = next(x for x in state(client)['records']['application'] if x['id'] == a['id'])
    assert current['data']['program_id'] == p['id'] and current['data']['status'] == 'preparing'
    assert current['data']['tracking']['completed_requirements'] == []


def test_material_checkbox_updates_progress_and_can_be_undone(client):
    p, c, a = application(client)
    client.patch(
        '/api/v1/workflow/records/' + p['id'],
        json={
            'revision': p['revision'],
            'data': {
                'fields': {
                    'documents': {'value': 'SOP'},
                    'transcripts': {'value': 'Official transcript'},
                }
            },
        },
    ).raise_for_status()

    def complete(ids):
        app = next(x for x in state(client)['records']['application'] if x['id'] == a['id'])
        result = client.patch(
            '/api/v1/workflow/records/' + a['id'],
            json={
                'revision': app['revision'],
                'data': {'tracking': {**app['data']['tracking'], 'completed_requirements': ids}},
            },
        )
        result.raise_for_status()
        return result.json()['data']['tracking']

    assert complete(['field:documents'])['draft_status'] == 'preparing'
    assert complete(['field:documents', 'field:transcripts'])['draft_status'] == 'ready'
    assert complete([])['draft_status'] == 'not_started'


def test_materials_include_document_limits_and_only_applicable_intake(client):
    p, c, a = application(client)
    first = add(
        client,
        'intake',
        {'program_id': p['id'], 'label': '2027 Fall', 'year': 2027, 'term': 'fall'},
    )
    second = add(
        client,
        'intake',
        {'program_id': p['id'], 'label': '2028 Fall', 'year': 2028, 'term': 'fall'},
    )
    client.patch(
        '/api/v1/workflow/records/' + a['id'],
        json={'revision': a['revision'], 'data': {'intake_id': first['id']}},
    ).raise_for_status()
    add(
        client,
        'document_requirement',
        {
            'program_id': p['id'],
            'intake_id': first['id'],
            'title': 'SOP',
            'prompt': 'Describe your research goals.',
            'limit': 500,
            'unit': 'words',
            'format': 'PDF',
            'language': 'English',
        },
    )
    add(
        client,
        'document_requirement',
        {'program_id': p['id'], 'intake_id': second['id'], 'title': 'Next cycle prompt'},
    )
    items = client.get('/api/v1/workflow/applications/' + a['id'] + '/materials').json()['items']
    assert len(items) == 1 and items[0]['id'] == 'material:sop'
    assert all(
        text in items[0]['text']
        for text in ['Describe your research goals.', '500 词', 'PDF', 'English']
    )


def test_chinese_recommender_status_is_saved_without_duplicate_person(client, monkeypatch):
    conv = thread(client)

    async def fake(context, schema, **kwargs):
        return (
            output(
                [
                    {
                        'name': 'save_recommender',
                        'arguments': {
                            'changes': {
                                'name': '王老师',
                                'email': 'wang@example.edu',
                                'contact_status': '已联系',
                                'type': '学术',
                                'relationship': '课程教师',
                            }
                        },
                    }
                ]
            ),
            {},
            'end_turn',
        )

    monkeypatch.setattr(runs, 'model_json', fake)
    for _ in range(2):
        run(
            client,
            'advisor',
            {
                'conversation_id': conv['id'],
                'text': '添加王老师为推荐人，他是我的课程教师，已联系，邮箱是 wang@example.edu',
            },
        )
    people = state(client)['records']['recommender']
    assert (
        len(people) == 1
        and people[0]['data']['contact_status'] == 'contacted'
        and people[0]['data']['type'] == 'academic'
    )
    assert not state(client)['records'].get('candidate')


def test_reference_keyword_aliases_match_official_catalog_behavior(client):
    client.app.state.catalog.put_reference(
        'program-alias',
        'program',
        {
            'id': 'alias',
            'title': 'Master of Computer Science',
            'university': 'Carnegie Mellon University',
            'country': 'US',
            'source_url': 'https://www.compassedu.hk/majr_99999',
            'imported_at': '2026-10-20',
        },
    )
    for query in ['CMU', '美国', 'CS']:
        rows = client.get('/api/v1/workflow/catalog/programs', params={'q': query}).json()[
            'programs'
        ]
        assert any(
            r['id'] == 'catalog-reference-program-alias'
            or (
                r['data']['university'] == 'Carnegie Mellon University'
                and r['data']['title'] == 'Master of Computer Science'
            )
            for r in rows
        )
