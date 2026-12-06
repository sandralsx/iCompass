from .test_advisor_selection import client as client
from app.workflow_materials import build_items, completed_ids


def requirement(rid, title, text, necessity='required'):
    return {
        'id': rid,
        'title': title,
        'text': text,
        'necessity': necessity,
        'category': 'materials',
    }


def test_realistic_screenshot_rules_collapse_to_six_materials():
    p = {
        'requirements': [
            requirement('eng', '英语能力测试', 'TOEFL、IELTS 或 Duolingo，非英语母语者提交。'),
            requirement('eng-age', '英语成绩时效', '成绩须在两年内。'),
            requirement(
                'gre', 'GRE（强烈建议）', '强烈建议GRE；无法提交时在SOP中解释。', 'recommended'
            ),
            requirement('gre-waive', 'GRE豁免', 'CMU在读学生或毕业生豁免GRE。', 'conditional'),
            requirement('gre-home', 'GRE at Home版本限制', '仅接受指定日期内的GRE at Home成绩。'),
            requirement('gre-age', 'GRE五年有效期', 'GRE成绩五年有效。'),
            requirement('letters', '推荐信数量与来源', '3封推荐信，至少2封来自教师或近期雇主。'),
            requirement('letters-max', '推荐信上限', '最多5封推荐信。'),
            requirement('sop', '目的陈述篇幅', '1–2页，研究兴趣、经历及攻读硕士的目标。'),
            requirement('trans', '成绩单', '各所院校最新成绩单PDF。'),
            requirement('fall', '仅秋季入学', '不接受春季入学。'),
        ],
        'fields': {
            'language': {
                'value': 'Conditional language-testing policy; review the official details'
            },
            'standardized_tests': {'value': 'GRE强烈建议提交；CMU在读毕业生可豁免。'},
            'recommendations': {'value': '提交3封推荐信，至少2封来自教师或近期雇主'},
            'transcripts': {'value': '各院校成绩单PDF'},
            'documents': {'value': '简历/CV（PDF）、1–2页目的陈述、成绩单PDF、推荐信'},
        },
    }
    items, _ = build_items(p, [])
    assert {x['id'] for x in items} == {
        'material:language',
        'material:standardized_tests',
        'material:recommendations',
        'material:sop',
        'material:cv',
        'material:transcripts',
    }
    gre = next(x for x in items if x['id'] == 'material:standardized_tests')
    assert (
        gre['necessity'] == 'recommended'
        and '五年' in gre['text']
        and 'at Home' in gre['text']
        and '豁免' in gre['text']
    )
    letters = next(x for x in items if x['id'] == 'material:recommendations')
    assert '3封' in letters['text'] and '最多5封' in letters['text']
    assert not any('Conditional' in x['text'] for x in items)
    assert completed_ids(items, ['requirement:gre-age']) == []
    assert completed_ids(items, ['field:standardized_tests']) == ['material:standardized_tests']


def test_not_required_exam_never_becomes_a_todo():
    for text in [
        '不需要 GRE。',
        'GRE is not required.',
        'The programme does not require GRE or GMAT.',
    ]:
        items, _ = build_items(
            {
                'requirements': [requirement('gre', 'GRE', text, 'not_accepted')],
                'fields': {'standardized_tests': {'value': text}},
            },
            [],
        )
        assert items == []


def test_bundle_splits_cv_sop_and_references_but_one_subrule_is_not_completion():
    p = {'fields': {'documents': {'value': 'CV（PDF）、SOP（500词）、推荐信3封'}}}
    items, _ = build_items(p, [])
    assert {x['title'] for x in items} == {'简历（CV）', '目的陈述（SOP）', '推荐信'}
    assert set(completed_ids(items, ['field:documents'])) == {x['id'] for x in items}
    assert completed_ids(items, ['material:cv']) == ['material:cv']


def test_essay_question_and_format_remain_visible_without_generic_document_row():
    p = {
        'requirements': [requirement('sop', 'Statement of Purpose', 'One to two pages.')],
        'fields': {'documents': {'value': 'CV、SOP、推荐信'}},
    }
    docs = [
        {
            'id': 'essay',
            'data': {
                'type': 'SOP',
                'title': 'Statement of Purpose',
                'prompt': 'Describe your research goals.',
                'limit': 500,
                'unit': 'words',
                'format': 'PDF',
                'language': 'English',
                'necessity': 'required',
            },
        }
    ]
    items, _ = build_items(p, docs)
    sop = next(x for x in items if x['id'] == 'material:sop')
    assert all(
        x in sop['text']
        for x in ['One to two pages.', 'Describe your research goals.', '500 词', 'PDF']
    )
    assert sum(x['id'] == 'material:sop' for x in items) == 1
    assert not any(x['title'] == '文书' for x in items)


def test_material_research_recovers_short_document_bullets_without_touching_shared_catalog(
    client, monkeypatch
):
    from .test_application_workspace import application
    from .test_advisor_selection import run
    from app import workflow_runs as runs
    from app.program_catalog import CatalogSnapshot
    from sqlalchemy import select, func

    p, c, a = application(client)
    url = p['data']['official_url']
    calls = []

    async def page(url, allowed_domain=None):
        return {
            'url': url,
            'title': 'Master of Science application documents',
            'text': 'Upload your admission documents. Resume or CV in PDF. One page letter of intent describing your interests. This page lists actual graduate admission materials for this specific programme.',
            'links': [],
        }

    async def model(context, schema, **kwargs):
        calls.append(context)
        docs = (
            []
            if len(calls) == 1
            else [
                {
                    'type': 'CV',
                    'title': '简历',
                    'prompt': 'Resume or CV in PDF.',
                    'limit': '',
                    'format': 'PDF',
                    'source_url': url,
                    'quote': 'Resume or CV in PDF.',
                    'necessity': 'required',
                },
                {
                    'type': 'SOP',
                    'title': '意向信',
                    'prompt': 'Describe your interests.',
                    'limit': 1,
                    'unit': 'pages',
                    'source_url': url,
                    'quote': 'One page letter of intent describing your interests.',
                    'necessity': 'required',
                },
            ]
        )
        return (
            {
                'fields': {},
                'requirements': [
                    {
                        'id': 'degree',
                        'title': '学历',
                        'text': 'Bachelor degree',
                        'category': 'academic',
                        'criteria': [
                            {'field': 'degree', 'minimum': "four-year bachelor equivalent"},
                            {'field': 'language', 'components': ['reading', 'writing']},
                        ],
                        'source_url': url,
                        'quote': 'This page lists actual graduate admission materials',
                    }
                ],
                'document_requirements': docs,
                'intakes': [],
                'summary': '',
            },
            {'input_tokens': 1},
            'end_turn',
        )

    monkeypatch.setattr(runs, 'fetch_page', page)
    monkeypatch.setattr(runs, 'model_json', model)
    with client.app.state.catalog.factory() as db:
        before = db.scalar(select(func.count()).select_from(CatalogSnapshot))
    job = run(client, 'research', {'program_id': p['id'], 'purpose': 'materials', 'refresh': True})
    assert job['status'] == 'succeeded', job
    items = client.get('/api/v1/workflow/applications/' + a['id'] + '/materials').json()['items']
    assert {i['id'] for i in items} == {'material:sop', 'material:cv'}
    assert '1 页' in next(i['text'] for i in items if i['id'] == 'material:sop')
    assert len(calls) == 2
    with client.app.state.catalog.factory() as db:
        assert db.scalar(select(func.count()).select_from(CatalogSnapshot)) == before


def test_prerequisite_mention_of_transcript_does_not_create_a_material():
    p = {
        'requirements': [
            {
                'id': 'prereq',
                'title': '先修课形式限制',
                'category': 'prerequisite',
                'text': '先修课须显示在成绩单上。',
                'necessity': 'conditional',
            }
        ]
    }
    items, resolved = build_items(p, [])
    assert items == [] and 'transcripts' not in resolved


def test_letter_of_intent_alias_is_an_independent_sop_item():
    items, _ = build_items(
        {},
        [
            {
                'id': 'intent',
                'data': {
                    'type': 'letter_of_intent',
                    'title': '一页意向书',
                    'prompt': '描述数据科学经历与兴趣，篇幅一页。',
                },
            }
        ],
    )
    assert len(items) == 1 and items[0]['id'] == 'material:sop'


def test_reference_count_is_not_hidden_by_submission_subrules():
    items, _ = build_items(
        {
            'requirements': [requirement('method', '推荐信提交方式', '推荐人通过机构邮箱提交。')],
            'fields': {'recommendations': {'value': '需要3封推荐信。'}},
        },
        [],
    )
    assert len(items) == 1 and '3封' in items[0]['text']


def test_official_reader_preserves_table_column_boundaries():
    from app.workflow_web import PageText

    page = PageText()
    page.feed(
        '<table><tr><th>Vancouver</th><th>Okanagan</th></tr><tr><td>100</td><td>90</td></tr></table>'
    )
    assert ' | Vancouver' in ''.join(page.parts) and ' | 100' in ''.join(page.parts)


def test_document_limit_already_in_prompt_is_not_repeated():
    items, _ = build_items(
        {},
        [
            {
                'id': 'sop',
                'data': {
                    'type': 'SOP',
                    'title': 'SOP',
                    'prompt': '1页意向信，说明经历。',
                    'limit': 1,
                    'unit': 'pages',
                },
            }
        ],
    )
    assert items[0]['text'] == '1页意向信，说明经历。'
