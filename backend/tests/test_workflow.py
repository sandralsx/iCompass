"""Offline vertical tests; fixtures never appear as production AI results."""

import base64
import io
import pytest
from fastapi.testclient import TestClient
from docx import Document
from pypdf import PdfWriter
from app.main import create_app
from app.workflow_models import WorkflowRun
from app.workflow_web import validate_url
from app.workflow_files import count_text
from app import workflow_runs as runs
from .session_helpers import prepare


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setenv('ICOMPASS_RESEARCH_TRANSPORT', 'local')
    application = create_app("sqlite:///" + str(tmp_path / "test.db"), seed=True)
    with TestClient(application) as c:
        prepare(c, account=True)
        yield c


def state(c):
    r = c.get('/api/v1/workflow/state')
    assert r.status_code == 200, r.text
    return r.json()


def add(c, kind, data):
    r = c.post('/api/v1/workflow/records', json={"kind": kind, "data": data})
    assert r.status_code == 200, r.text
    return r.json()


def patch(c, row, data, revision=None):
    return c.patch(
        '/api/v1/workflow/records/' + row['id'],
        json={"revision": revision or row['revision'], "data": data},
    )


def operation(c, kind, data, key=None):
    r = c.post('/api/v1/workflow/runs', json={"kind": kind, "data": data, "request_id": key})
    assert r.status_code == 200, r.text
    return c.get('/api/v1/workflow/runs/' + r.json()['id']).json()


def program(c, name='A', country='GB'):
    r = c.post(
        '/api/v1/workflow/programs/import',
        json={
            "official_url": "https://example.edu/" + name,
            "university": "Example University " + name,
            "title": "Master " + name,
            "country": country,
        },
    )
    assert r.status_code == 200, r.text
    return r.json()


def source(
    c,
    p,
    text='Applicants must submit a CV and IELTS 7.0. These requirements apply to the 2027 intake.',
):
    r = c.post(
        '/api/v1/workflow/programs/' + p['id'] + '/sources',
        json={"text": text, "url": p['data']['official_url']},
    )
    assert r.status_code == 200, r.text
    return r.json()


def req(rid, field, source_id, minimum=None, scale=None, necessity='required', category='language'):
    criteria = [{"field": field, "minimum": minimum, "scale": scale}]
    return {
        "id": rid,
        "title": rid,
        "category": category,
        "text": "Confirmed requirement " + rid,
        "necessity": necessity,
        "operator": "AND",
        "criteria": criteria,
        "applicable_cycle": "2027",
        "source_ids": [source_id],
        "quote": "Applicants must submit a CV and IELTS 7.0.",
        # This helper represents a user-confirmed rule, as stated in its text.
        # Raw model extractions remain reviewed=False and have separate tests.
        "reviewed": True,
    }


def app_for(c, p):
    intake = add(
        c, 'intake', {"program_id": p['id'], "year": 2027, "term": "fall", "label": "2027 fall"}
    )
    return add(
        c,
        'application',
        {"program_id": p['id'], "intake_id": intake['id'], "priority": 1, "reason": "user chose"},
    )


def set_profile(c, change):
    old = c.get('/api/v1/advising/state').json()
    profile = old['standard_profile']
    for root, values in change.items():
        profile[root].update(values)
    r = c.patch('/api/v1/advising/state', json={"standard_profile": profile})
    assert r.status_code == 200, r.text
    return profile


def test_migrate_and_restore_without_touching_background(client):
    profile = set_profile(
        client, {"education": {"university": "Existing School", "major": "Design"}}
    )
    first = state(client)
    second = state(client)
    assert first['background'] == profile
    assert first['records'].keys() == second['records'].keys()
    assert first['records']['program'] == second['records']['program']
    assert client.get('/api/v1/advising/state').json()['standard_profile'] == profile
    assert first['schema_version'] == 1


def test_preferences_cross_country_unknown_and_revision(client):
    pref = state(client)['records']['preferences'][0]
    saved = patch(
        client,
        pref,
        {
            "directions": ["Public Policy", "Human Computer Interaction"],
            "countries": ["GB", "SG", "HK"],
            "budget": {"amount": None, "currency": "GBP", "basis": "unknown"},
            "windows": [{"year": None, "term": "undecided"}],
            "hard": ["budget"],
        },
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()['data']['budget']['amount'] is None
    assert patch(client, pref, {"notes": "must not overwrite"}).status_code == 409
    assert (
        patch(client, saved.json(), {"countries": ["GB"], "excluded_countries": ["GB"]}).status_code
        == 422
    )


def test_workspace_isolation_record_and_download(client):
    state(client)
    p = program(client)
    prepare(client)
    with TestClient(client.app) as other:
        prepare(other)
        r = other.patch(
            '/api/v1/workflow/records/' + p['id'],
            json={"revision": p['revision'], "data": {"title": "stolen"}},
        )
        assert r.status_code == 404
        assert other.get('/api/v1/workflow/files/' + p['id'] + '/download').status_code == 404


def test_guest_model_access_and_manual_persistence(client):
    with TestClient(client.app) as guest:
        prepare(guest)
        state(guest)
        c = add(
            guest,
            'conversation',
            {"role": "advisor", "scope": {"type": "workspace"}, "title": "undecided"},
        )
        r = guest.post(
            '/api/v1/workflow/runs',
            json={
                "kind": "advisor",
                "data": {"conversation_id": c['id'], "text": "I am undecided"},
            },
        )
        assert r.status_code == 200
        assert (
            guest.get('/api/v1/workflow/runs/' + r.json()['id']).json()['status'] == 'failed'
        )  # no configured model, not a login gate
        p = program(guest, 'guest')
        add(guest, 'candidate', {"program_id": p['id']})
        assert len(state(guest)['records']['candidate']) == 1


def test_duplicate_candidate_and_multiple_intakes(client):
    state(client)
    p = program(client)
    a = add(client, 'candidate', {"program_id": p['id']})
    b = add(client, 'candidate', {"program_id": p['id']})
    assert a['id'] == b['id']
    other = program(client, 'B')
    i = add(
        client, 'intake', {"program_id": other['id'], "year": 2027, "term": "fall", "label": "2027"}
    )
    assert (
        client.post(
            '/api/v1/workflow/records',
            json={"kind": "candidate", "data": {"program_id": p['id'], "intake_id": i['id']}},
        ).status_code
        == 422
    )


def test_file_validation_and_scanned_pdf_failure(client):
    state(client)
    assert (
        client.post(
            '/api/v1/workflow/files',
            json={"filename": "x.exe", "content_base64": base64.b64encode(b'bad').decode()},
        ).status_code
        == 422
    )
    writer = PdfWriter()
    writer.add_blank_page(width=600, height=800)
    out = io.BytesIO()
    writer.write(out)
    r = client.post(
        '/api/v1/workflow/files',
        json={"filename": "scan.pdf", "content_base64": base64.b64encode(out.getvalue()).decode()},
    )
    assert r.status_code == 200
    job = operation(client, 'parse', {"file_id": r.json()['id']})
    assert job['status'] == 'failed' and '扫描件' in job['error']


def test_text_parse_without_model_is_real_needs_input(client):
    state(client)
    file = client.post(
        '/api/v1/workflow/files/paste',
        json={
            "title": "CV",
            "text": "A real university experience. I implemented a research prototype and analyzed the results.",
        },
    ).json()
    job = operation(client, 'parse', {"file_id": file['id']})
    assert job['status'] == 'needs_input'
    extraction = state(client)['records']['extraction'][0]['data']
    assert extraction['pages'][0]['text'].startswith('A real') and extraction['fields'] == []


def test_resume_preview_conflict_and_explicit_merge(client, monkeypatch):
    state(client)
    set_profile(client, {"education": {"university": "Old School"}})
    monkeypatch.setenv('DEEPSEEK_API_KEY', 'fixture-not-live')

    async def fake(context, schema, **kwargs):
        return (
            {
                "fields": [
                    {"path": "education.university", "value": "New School", "quote": "New School"}
                ],
                "experiences": [
                    {
                        "title": "Prototype",
                        "type": "project",
                        "description": "Built prototype",
                        "quote": "Built prototype",
                    }
                ],
                "unknowns": [],
            },
            {"input_tokens": 12},
            'end_turn',
        )

    monkeypatch.setattr(runs, 'model_json', fake)
    file = client.post(
        '/api/v1/workflow/files/paste',
        json={"text": "New School. Built prototype with a project team and reported results."},
    ).json()
    job = operation(client, 'parse', {"file_id": file['id']})
    assert job['status'] == 'succeeded', job
    ext = next(
        e
        for e in state(client)['records']['extraction']
        if e['id'] == job['result']['extraction_id']
    )
    assert state(client)['background']['education']['university'] == 'Old School'
    assert ext['data']['fields'][0]['source']['verified']
    body = {
        "profile_signature": ext['data']['profile_signature'],
        "fields": [{"index": 0, "overwrite": False}],
        "experiences": [],
    }
    assert (
        client.post('/api/v1/workflow/extractions/' + ext['id'] + '/merge', json=body).status_code
        == 409
    )
    body['fields'][0]['overwrite'] = True
    body['experiences'] = [{"index": 0}]
    merged = client.post('/api/v1/workflow/extractions/' + ext['id'] + '/merge', json=body)
    assert merged.status_code == 200, merged.text
    assert state(client)['background']['education']['university'] == 'New School'
    assert state(client)['records']['experience'][0]['data']['confirmed']
    assert (
        client.post('/api/v1/workflow/extractions/' + ext['id'] + '/merge', json=body).status_code
        == 409
    )


def test_advisor_proposals_do_not_silently_write_or_favorite(client, monkeypatch):
    state(client)

    async def fake(context, schema, **kwargs):
        assert context['confirmed_background']['education'] is not None
        return (
            {
                "reply": "We can explore design and data.",
                "questions": ["Which courses did you enjoy?"],
                "directions": [],
                "preference_proposal": {"directions": ["Design"], "undecided": False},
                "sources": [],
            },
            {},
            'end_turn',
        )

    monkeypatch.setattr(runs, 'model_json', fake)
    conv = add(
        client,
        'conversation',
        {"title": "Explore", "role": "advisor", "scope": {"type": "workspace"}},
    )
    first = operation(
        client,
        'advisor',
        {"conversation_id": conv['id'], "text": "I mentioned Stanford but am not choosing it."},
        key='same-message',
    )
    duplicate = operation(
        client,
        'advisor',
        {"conversation_id": conv['id'], "text": "I mentioned Stanford but am not choosing it."},
        key='same-message',
    )
    assert first['id'] == duplicate['id']
    s = state(client)
    assert s['records']['preferences'][0]['data']['directions'] == [] and not s['records'].get(
        'candidate'
    )
    assert len(s['records']['message']) == 2
    mid = first['result']['message_id']
    revision = s['records']['preferences'][0]['revision']
    accepted = client.post(
        '/api/v1/workflow/messages/' + mid + '/preferences', json={"revision": revision}
    )
    assert accepted.status_code == 200, accepted.text
    assert state(client)['records']['preferences'][0]['data']['directions'] == ['Design']


def test_discovery_requires_actual_support_and_does_not_favorite(client, monkeypatch):
    state(client)

    async def fake_model(context, schema, **kwargs):
        assert kwargs['search'] is True
        return (
            {
                "programs": [
                    {
                        "university": "Example",
                        "title": "Real MSc",
                        "official_url": "https://example.edu/real",
                        "quote": "Real MSc is a degree",
                        "reason": "relevant",
                    },
                    {
                        "university": "Example",
                        "title": "Invented",
                        "official_url": "https://example.edu/bad",
                        "quote": "THIS DOES NOT APPEAR",
                    },
                ],
                "note": "Only supported identities.",
            },
            {},
            'end_turn',
        )

    async def fake_page(url, allowed_domain=None):
        return {
            "url": url,
            "title": "Admissions",
            "text": "Real MSc is a degree. The actual official content is here with admissions and program facts.",
            "links": [],
        }

    monkeypatch.setattr(runs, 'model_json', fake_model)
    monkeypatch.setattr(runs, 'fetch_page', fake_page)
    job = operation(client, 'discover', {"n": 8})
    assert job['status'] == 'partial', job
    assert job['result']['actual_count'] == 1
    assert not state(client)['records'].get('candidate')


def test_research_rejects_unsupported_claims_and_preserves_checks(client, monkeypatch):
    state(client)
    p = program(client)
    p = patch(
        client,
        p,
        {
            "manual_checks": {
                "duration": {
                    "value": "12 months confirmed by user",
                    "status": "reviewed",
                    "source_ids": [],
                    "quote": "",
                    "cycle": "",
                    "note": "user check",
                }
            }
        },
    ).json()

    async def fake_page(url, allowed_domain=None):
        return {
            "url": url,
            "title": "Admissions",
            "text": "The course takes twelve months. Applicants must submit a CV and IELTS 7.0. Current official program details.",
            "links": [],
        }

    async def fake_model(context, schema, **kwargs):
        return (
            {
                "fields": {
                    "duration": {
                        "value": {"months": 12},
                        "source_url": p['data']['official_url'],
                        "quote": "The course takes twelve months.",
                    },
                    "tuition": {
                        "value": 1234,
                        "source_url": p['data']['official_url'],
                        "quote": "not in page",
                    },
                },
                "requirements": [],
                "document_requirements": [],
                "intakes": [],
                "summary": "official snapshot",
            },
            {},
            'end_turn',
        )

    monkeypatch.setattr(runs, 'fetch_page', fake_page)
    monkeypatch.setattr(runs, 'model_json', fake_model)
    job = operation(client, 'research', {"program_id": p['id']})
    assert job['status'] == 'succeeded', job
    updated = next(r for r in state(client)['records']['program'] if r['id'] == p['id'])
    assert updated['data']['fields']['duration']['status'] == 'needs_review'
    assert 'tuition' not in updated['data']['fields']
    assert updated['data']['manual_checks']['duration']['value'] == '12 months confirmed by user'


def test_recommendation_n8_shortage_and_manual_final_selection(client, monkeypatch):
    state(client)
    ps = [program(client, x) for x in ['A', 'B']]
    for p in ps:
        add(client, 'candidate', {"program_id": p['id']})

    async def fake(context, schema, **kwargs):
        assert context['requested'] == 8
        return (
            {
                "items": [
                    {"program_id": p['id'], "reason": "fit", "pros": [], "cons": [], "unknowns": []}
                    for p in ps
                ]
                + [{"program_id": "invented"}],
                "shortage": "Only two supported candidates.",
                "basis": "User priorities",
            },
            {},
            'end_turn',
        )

    monkeypatch.setattr(runs, 'model_json', fake)
    job = operation(client, 'recommend', {"n": 8})
    assert job['result']['actual'] == 2 and job['result']['requested'] == 8
    assert not state(client)['records'].get('application')


def test_language_or_and_grading_rules_do_not_invent_tasks(client):
    state(client)
    p = program(client)
    src = source(client, p)
    language = req('accepted English', 'IELTS', src['id'], 7, 9)
    language['operator'] = 'OR'
    language['criteria'].append({"field": "TOEFL", "minimum": 100, "scale": 120})
    gre = req('GRE optional', 'GRE', src['id'], 320, 340, 'optional', 'standardized')
    gpa = req('GPA', 'gpa', src['id'], 3.5, 4, 'required', 'academic')
    p = next(r for r in state(client)['records']['program'] if r['id'] == p['id'])
    updated = patch(client, p, {"requirements": [language, gre, gpa]})
    assert updated.status_code == 200, updated.text
    p = updated.json()
    app = app_for(client, p)
    set_profile(
        client,
        {
            "language": {"IELTS": 7.5, "IELTS_status": "has_value", "TOEFL_status": "none"},
            "education": {"gpa": {"value": 4.1, "scale": 5}},
        },
    )
    result = client.post('/api/v1/workflow/plans', json={"application_ids": [app['id']]})
    assert result.status_code == 200, result.text
    s = state(client)
    items = s['records']['gap'][0]['data']['items']
    assert items[0]['status'] == 'met'
    assert items[1]['status'] == 'not_applicable'
    assert items[2]['status'] == 'information_needed'
    assert not any(
        'TOEFL' in t['data']['title'] or 'GRE optional' in t['data']['title']
        for t in s['records']['task']
    )


def test_shared_tasks_keep_manual_edits_and_completion(client):
    state(client)
    apps = []
    for name in ['A', 'B']:
        p = program(client, name)
        src = source(client, p)
        p = next(r for r in state(client)['records']['program'] if r['id'] == p['id'])
        updated = patch(
            client,
            p,
            {"requirements": [req('CV', 'materials.cv_status', src['id'], category='materials')]},
        )
        assert updated.status_code == 200, updated.text
        p = updated.json()
        apps.append(app_for(client, p))
    set_profile(client, {"materials": {"cv_status": "not_prepared"}})
    body = {"application_ids": [a['id'] for a in apps]}
    assert client.post('/api/v1/workflow/plans', json=body).status_code == 200
    tasks = state(client)['records']['task']
    shared = next(t for t in tasks if t['data']['origin_key'] == 'shared:materials.cv_status')
    assert len(shared['data']['application_ids']) == 2
    edited = patch(
        client, shared, {"title": "My custom CV task", "status": "done", "user_date": "2026-11-12"}
    )
    assert edited.status_code == 200
    custom = add(client, 'task', {"title": "Independent custom task"})
    assert client.post('/api/v1/workflow/plans', json=body).status_code == 200
    fresh = next(t for t in state(client)['records']['task'] if t['id'] == shared['id'])
    assert (
        fresh['data']['title'] == 'My custom CV task'
        and fresh['data']['status'] == 'done'
        and fresh['data']['user_date'] == '2026-11-12'
    )
    assert any(t['id'] == custom['id'] for t in state(client)['records']['task'])


def test_task_dependency_cycles_rejected(client):
    state(client)
    a = add(client, 'task', {"title": "A"})
    b = add(client, 'task', {"title": "B", "dependencies": [a['id']]})
    assert patch(client, a, {"dependencies": [b['id']]}).status_code == 422


def test_document_binding_and_draft_letter_type(client):
    state(client)
    a, b = program(client, 'A'), program(client, 'B')
    app = app_for(client, a)
    reqrow = add(
        client,
        'document_requirement',
        {"title": "SOP", "type": "SOP", "program_id": b['id'], "prompt": "Actual question"},
    )
    assert (
        client.post(
            '/api/v1/workflow/records',
            json={
                "kind": "document",
                "data": {
                    "title": "Bad",
                    "application_id": app['id'],
                    "requirement_id": reqrow['id'],
                },
            },
        ).status_code
        == 422
    )
    person = add(
        client,
        'recommender',
        {
            "name": "Known supervisor",
            "email": "supervisor@example.edu",
            "type": "professional",
            "relationship": "Actual internship",
        },
    )
    assert (
        client.post(
            '/api/v1/workflow/records',
            json={
                "kind": "document",
                "data": {
                    "title": "Bad academic",
                    "type": "academic_letter",
                    "recommender_id": person['id'],
                },
            },
        ).status_code
        == 422
    )
    letter = add(
        client,
        'document',
        {
            "title": "Professional draft",
            "type": "professional_letter",
            "recommender_id": person['id'],
        },
    )
    assert letter['data']['draft_status'] == 'for_recommender_review'


def test_writing_accepts_general_prompt_and_preserves_accepted_changes(client, monkeypatch):
    state(client)
    doc = add(client, 'document', {"title": "SOP draft", "type": "SOP", "content": "Original"})
    reqrow = add(
        client,
        'document_requirement',
        {
            "title": "Actual SOP",
            "prompt": "Explain your real goals.",
            "type": "SOP",
            "limit": 3,
            "unit": "words",
        },
    )
    doc = patch(client, doc, {"requirement_id": reqrow['id']}).json()
    material = add(
        client,
        'material',
        {
            "title": "Confirmed story",
            "confirmed": True,
            "action": "Built prototype",
            "uses": ["writing"],
        },
    )
    doc = patch(client, doc, {"material_ids": [material['id']]}).json()

    async def fake(context, schema, **kwargs):
        return (
            {
                "content": "Proposed new text",
                "feedback": "Specific revision",
                "material_proposals": [],
                "questions": [],
                "used_material_ids": [material['id']],
                "customization": [],
            },
            {},
            'end_turn',
        )

    monkeypatch.setattr(runs, 'model_json', fake)
    job = operation(client, 'write', {"document_id": doc['id'], "action": "revise"})
    assert job['status'] == 'succeeded', job
    current = next(d for d in state(client)['records']['document'] if d['id'] == doc['id'])
    assert current['data']['content'] == 'Original'
    accepted = client.post(
        '/api/v1/workflow/versions/' + job['result']['version_id'] + '/accept',
        json={"revision": current['revision']},
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()['data']['content'] == 'Proposed new text'
    assert (
        client.get('/api/v1/workflow/records/' + doc['id'] + '/history').json()[-1]['data'][
            'content'
        ]
        == 'Original'
    )


def test_stale_writing_suggestion_cannot_replace_new_manual_content(client, monkeypatch):
    state(client)
    reqrow = add(
        client, 'document_requirement', {"title": "SOP", "prompt": "Real prompt", "type": "SOP"}
    )
    doc = add(
        client, 'document', {"title": "SOP", "requirement_id": reqrow['id'], "content": "Original"}
    )

    async def fake(context, schema, **kwargs):
        return (
            {
                "content": "AI revision",
                "feedback": "review",
                "questions": [],
                "material_proposals": [],
                "used_material_ids": [],
                "customization": [],
            },
            {},
            'end_turn',
        )

    monkeypatch.setattr(runs, 'model_json', fake)
    job = operation(client, 'write', {"document_id": doc['id'], "action": "revise"})
    assert job['status'] == 'succeeded'
    updated = patch(client, doc, {"content": "New manual text"}).json()
    assert (
        client.post(
            '/api/v1/workflow/versions/' + job['result']['version_id'] + '/accept',
            json={"revision": updated['revision']},
        ).status_code
        == 409
    )


def test_writing_uses_workspace_stories_without_permission_gates(client, monkeypatch):
    state(client)
    doc = add(client, 'document', {"title": "CV", "type": "CV", "content": "Original"})
    for title, extra in [
        ('unconfirmed', {}),
        ('hidden', {'confirmed': True, 'hidden': True}),
        ('private', {'confirmed': True, 'uses': []}),
        ('allowed', {'confirmed': True, 'uses': ['writing']}),
    ]:
        m = add(client, 'material', {"title": title, **extra})
        doc = patch(client, doc, {"material_ids": [*doc['data']['material_ids'], m['id']]}).json()

    async def fake(context, schema, **kwargs):
        assert [m['data']['title'] for m in context['permitted_materials']] == [
            'unconfirmed',
            'private',
            'allowed',
        ]
        return (
            {
                "content": "Based on allowed story",
                "feedback": "ok",
                "questions": [],
                "material_proposals": [],
                "used_material_ids": [],
                "customization": [],
            },
            {},
            'end_turn',
        )

    monkeypatch.setattr(runs, 'model_json', fake)
    assert (
        operation(client, 'write', {"document_id": doc['id'], "action": "revise"})['status']
        == 'succeeded'
    )


def test_teacher_is_separate_and_recommender_no_false_agreement(client, monkeypatch):
    state(client)
    teacher = add(
        client,
        'conversation',
        {"role": "teacher", "scope": {"type": "workspace"}, "title": "Story"},
    )
    advisor = add(
        client,
        'conversation',
        {"role": "advisor", "scope": {"type": "workspace"}, "title": "Explore"},
    )
    assert teacher['id'] != advisor['id']
    person = add(
        client,
        'recommender',
        {
            "name": "Actual teacher",
            "email": "teacher@example.edu",
            "type": "academic",
            "relationship": "Taught a course",
        },
    )
    job = operation(client, 'contact', {"recommender_id": person['id']})
    assert job['status'] == 'failed' and '配置' in job['error']
    assert (
        next(r for r in state(client)['records']['recommender'] if r['id'] == person['id'])['data'][
            'contact_status'
        ]
        == 'considering'
    )


def test_docx_template_preserves_header_footer_and_body(client):
    state(client)
    person = add(
        client,
        'recommender',
        {
            "name": "Actual Prof",
            "email": "prof@example.edu",
            "type": "academic",
            "relationship": "Course teacher",
        },
    )
    doc = add(
        client,
        'document',
        {
            "title": "Academic review draft",
            "type": "academic_letter",
            "recommender_id": person['id'],
            "content": 'A real statement.\n' * 180,
        },
    )
    template = Document()
    template.sections[0].header.paragraphs[0].text = 'User letterhead'
    template.sections[0].footer.paragraphs[0].text = 'Original footer'
    template.add_paragraph('{{DOCUMENT_BODY}}')
    out = io.BytesIO()
    template.save(out)
    uploaded = client.post(
        '/api/v1/workflow/files',
        json={
            "filename": "letterhead.docx",
            "purpose": "template",
            "content_base64": base64.b64encode(out.getvalue()).decode(),
        },
    )
    assert uploaded.status_code == 200, uploaded.text
    job = operation(
        client, 'export', {"document_id": doc['id'], "template_id": uploaded.json()['id']}
    )
    assert job['status'] == 'succeeded', job
    result = client.get('/api/v1/workflow/files/' + job['result']['export_id'] + '/download')
    assert result.status_code == 200
    rendered = Document(io.BytesIO(result.content))
    assert rendered.sections[0].header.paragraphs[0].text == 'User letterhead'
    footer = ' '.join(p.text for p in rendered.sections[0].footer.paragraphs)
    assert 'Original footer' in footer and '未认可草稿' in footer
    assert sum('A real statement.' in p.text for p in rendered.paragraphs) == 180


def test_public_web_reader_blocks_private_addresses():
    for url in [
        'http://127.0.0.1/',
        'https://10.0.0.2/',
        'http://localhost/',
        'http://x.local/',
        'file:///tmp/a',
        'https://u:p@example.edu/',
        'https://example.edu:8000/',
    ]:
        with pytest.raises(ValueError):
            validate_url(url)


def test_real_text_metrics():
    assert count_text('One two three')['words'] == 3
    assert count_text('真实素材')['words'] == 4
    assert count_text('Hello 🙂')['characters'] == 7


def test_guest_question_draft_survives_registration(client):
    with TestClient(client.app) as guest:
        prepare(guest)
        state(guest)
        conv = add(
            guest,
            'conversation',
            {
                "role": "advisor",
                "scope": {"type": "workspace"},
                "title": "Unsure",
                "draft": "Keep this question after login.",
            },
        )
        r = guest.post(
            '/api/v1/auth/register',
            json={"email": "draft@example.test", "password": "DraftPassword123"},
        )
        assert r.status_code == 200, r.text
        guest.headers['X-CSRF-Token'] = r.json()['csrf_token']
        restored = state(guest)
        assert (
            next(c for c in restored['records']['conversation'] if c['id'] == conv['id'])['data'][
                'draft'
            ]
            == 'Keep this question after login.'
        )


def test_restart_recovers_records_and_marks_running_job_interrupted(client):
    state(client)
    p = program(client, 'restore')
    candidate = add(client, 'candidate', {"program_id": p['id']})
    identity = prepare(client)
    store = client.app.state.identities
    with store.workspace_factory(identity['workspace_id'])() as session:
        job = WorkflowRun(
            kind='research',
            fingerprint='restart',
            request_key='restart',
            status='running',
            payload={"data": {"program_id": p['id']}},
            worker='old-process',
        )
        session.add(job)
        session.commit()
        rid = job.id
    replacement = create_app(str(client.app.state.engine.url), seed=True)
    with TestClient(replacement) as restored:
        restored.cookies.update(client.cookies)
        prepare(restored)
        again = state(restored)
        assert any(c['id'] == candidate['id'] for c in again['records']['candidate'])
        assert restored.get('/api/v1/workflow/runs/' + rid).json()['status'] == 'interrupted'


def test_single_required_exam_has_real_dependency_chain(client):
    state(client)
    p = program(client, 'exam')
    src = source(client, p)
    p = next(r for r in state(client)['records']['program'] if r['id'] == p['id'])
    p = patch(client, p, {"requirements": [req('IELTS target', 'IELTS', src['id'], 7, 9)]}).json()
    a = app_for(client, p)
    set_profile(client, {"language": {"IELTS": 6, 'IELTS_status': 'has_value'}})
    r = client.post('/api/v1/workflow/plans', json={"application_ids": [a['id']]})
    assert r.status_code == 200, r.text
    tasks = state(client)['records']['task']
    steps = [t for t in tasks if t['data']['title'].startswith('IELTS ·')]
    assert len(steps) == 5 and all(t['data']['dependencies'] for t in steps)
    assert not any('TOEFL' in t['data']['title'] for t in tasks)


def test_material_change_only_invalidates_related_documents(client):
    state(client)
    m = add(client, 'material', {"title": "Story", "confirmed": True})
    a = add(client, 'document', {"title": "A", "type": "CV", "material_ids": [m['id']]})
    b = add(client, 'document', {"title": "B", "type": "CV"})
    assert patch(client, m, {"action": "Corrected action"}).status_code == 200
    docs = {r['id']: r for r in state(client)['records']['document']}
    assert docs[a['id']]['data']['stale'] and not docs[b['id']]['data']['stale']


def test_version_diff_uses_saved_text(client):
    state(client)
    doc = add(client, 'document', {"title": "CV", "type": "CV", "content": "Original line\n"})
    changed = patch(client, doc, {"content": "New line\n"})
    assert changed.status_code == 200
    v = state(client)['records']['document_version'][0]
    diff = client.get('/api/v1/workflow/versions/' + v['id'] + '/diff')
    assert diff.status_code == 200
    assert diff.json()['segments']


def test_explicit_chat_instruction_updates_preferences_with_undo(client, monkeypatch):
    state(client)
    conv = add(
        client,
        'conversation',
        {"role": "advisor", "scope": {"type": "workspace"}, "title": "Budget"},
    )

    async def fake(context, schema, **kwargs):
        return (
            {
                "reply": "Budget updated.",
                "questions": [],
                "directions": [],
                "preference_proposal": {
                    "budget": {"amount": 20000, "currency": "USD", "basis": "annual_tuition"}
                },
                "sources": [],
                "actions": [],
            },
            {},
            'end_turn',
        )

    monkeypatch.setattr(runs, 'model_json', fake)
    run = operation(
        client,
        'advisor',
        {"conversation_id": conv['id'], "text": "请把预算修改为每年学费 20000 USD。"},
    )
    s = state(client)
    assert s['records']['preferences'][0]['data']['budget']['amount'] == 20000
    mid = run['result']['message_id']
    assert (
        client.post('/api/v1/workflow/messages/' + mid + '/preferences/undo', json={}).status_code
        == 200
    )
    assert state(client)['records']['preferences'][0]['data']['budget']['amount'] is None


def test_model_selects_real_read_tool_before_answer(client, monkeypatch):
    state(client)
    p = program(client, 'tool')
    conv = add(
        client,
        'conversation',
        {"role": "advisor", "scope": {"type": "program", "id": p['id']}, "title": "Read"},
    )
    calls = []

    async def fake(context, schema, **kwargs):
        calls.append(context)
        if len(calls) == 1:
            return (
                {
                    "reply": "I will read this saved project.",
                    "questions": [],
                    "directions": [],
                    "preference_proposal": None,
                    "sources": [],
                    "actions": [{"name": "read_program", "arguments": {"program_id": p['id']}}],
                },
                {"input_tokens": 5},
                'end_turn',
            )
        assert context['tool_results'][0]['result']['id'] == p['id']
        return (
            {
                "reply": "This program is still awaiting research.",
                "questions": [],
                "directions": [],
                "preference_proposal": None,
                "sources": [],
                "actions": [],
            },
            {"input_tokens": 4},
            'end_turn',
        )

    monkeypatch.setattr(runs, 'model_json', fake)
    job = operation(
        client,
        'advisor',
        {"conversation_id": conv['id'], "text": "Read the selected saved program."},
    )
    assert job['status'] == 'succeeded' and len(calls) == 2 and job['usage']['input_tokens'] == 9
    assert any('read_program' in e['text'] for e in job['events'])


def test_missing_model_is_failed_not_a_template_response(client):
    state(client)
    c = add(
        client,
        'conversation',
        {"role": "advisor", "scope": {"type": "workspace"}, "title": "No model"},
    )
    job = operation(
        client, 'advisor', {"conversation_id": c['id'], "text": "Ask about my interests"}
    )
    assert job['status'] == 'failed' and '配置' in job['error']
    assert not any(m['data']['role'] == 'assistant' for m in state(client)['records']['message'])


def test_manual_gap_check_has_evidence_and_expires_after_background_change(client):
    state(client)
    p = program(client, 'manual')
    src = source(client, p)
    p = next(r for r in state(client)['records']['program'] if r['id'] == p['id'])
    p = patch(
        client,
        p,
        {"requirements": [req('CV', 'materials.cv_status', src['id'], category='materials')]},
    ).json()
    a = app_for(client, p)
    r = client.post(
        '/api/v1/workflow/applications/' + a['id'] + '/requirement-checks',
        json={
            "revision": a['revision'],
            "requirement_id": "CV",
            "status": "met",
            "reason": "I inspected my current CV against the official format.",
            "evidence_ids": [],
        },
    )
    assert r.status_code == 200, r.text
    assert (
        client.post('/api/v1/workflow/plans', json={"application_ids": [a['id']]}).status_code
        == 200
    )
    g = state(client)['records']['gap'][0]
    assert g['data']['items'][0]['status'] == 'met'
    set_profile(client, {"education": {"major": "New field"}})
    assert (
        client.post('/api/v1/workflow/plans', json={"application_ids": [a['id']]}).status_code
        == 200
    )
    g = state(client)['records']['gap'][0]
    assert (
        g['data']['items'][0]['status'] == 'information_needed'
        and '旧人工核对' in g['data']['items'][0]['reason']
    )


def test_document_can_use_imported_experiences_without_selection(client, monkeypatch):
    state(client)
    experience = add(
        client,
        'experience',
        {
            "title": "Confirmed but not selected",
            "confirmed": True,
            "contribution": "Built a prototype",
            "uses": ["writing"],
        },
    )
    doc = add(client, 'document', {"title": "CV", "type": "CV"})

    async def fake(context, schema, **kwargs):
        assert [r['id'] for r in context['confirmed_experiences']] == [experience['id']]
        return (
            {
                "content": "A grounded draft",
                "feedback": "Only selected experience.",
                "questions": [],
                "material_proposals": [],
                "used_material_ids": [],
                "customization": [],
            },
            {},
            'end_turn',
        )

    monkeypatch.setattr(runs, 'model_json', fake)
    assert (
        operation(client, 'write', {"document_id": doc['id'], "action": "draft"})['status']
        == 'succeeded'
    )


def test_running_operation_can_really_be_stopped(client, monkeypatch):
    import asyncio, threading

    state(client)
    conv = add(
        client,
        'conversation',
        {"role": "advisor", "scope": {"type": "workspace"}, "title": "Stop test"},
    )
    entered = threading.Event()

    async def fake(context, schema, **kwargs):
        entered.set()
        await asyncio.sleep(60)

    monkeypatch.setattr(runs, 'model_json', fake)
    responses = []
    thread = threading.Thread(
        target=lambda: responses.append(
            client.post(
                '/api/v1/workflow/runs',
                json={
                    "kind": "advisor",
                    "data": {"conversation_id": conv['id'], "text": "Wait until stopped"},
                    "request_id": "stop-test",
                },
            )
        ),
        daemon=True,
    )
    thread.start()
    assert entered.wait(8)
    job = next(
        r for r in state(client)['runs'] if r['kind'] == 'advisor' and r['status'] == 'running'
    )
    stopped = client.post('/api/v1/workflow/runs/' + job['id'] + '/stop', json={})
    assert stopped.status_code == 200, stopped.text
    thread.join(8)
    assert not thread.is_alive()
    assert client.get('/api/v1/workflow/runs/' + job['id']).json()['status'] == 'interrupted'


def test_unknown_recommender_count_is_not_zero(client):
    state(client)
    p = program(client, 'unknown-letters')
    src = source(client, p)
    p = next(r for r in state(client)['records']['program'] if r['id'] == p['id'])
    p = patch(
        client,
        p,
        {"requirements": [req('Letter count', 'recommenders', src['id'], 3, category='materials')]},
    ).json()
    a = app_for(client, p)
    assert (
        client.post('/api/v1/workflow/plans', json={"application_ids": [a['id']]}).status_code
        == 200
    )
    item = state(client)['records']['gap'][0]['data']['items'][0]
    assert item['status'] == 'information_needed' and '不能当作零' in item['reason']


def test_preparing_and_awaiting_exam_states_remain_distinct(client):
    state(client)
    p = program(client, 'exam-status')
    src = source(client, p)
    p = next(r for r in state(client)['records']['program'] if r['id'] == p['id'])
    p = patch(client, p, {"requirements": [req('IELTS', 'IELTS', src['id'], 7, 9)]}).json()
    a = app_for(client, p)
    exam = add(
        client,
        'exam',
        {
            "type": "IELTS",
            "category": "language",
            "status": "preparing",
            "version": "Academic",
            "scale": 9,
        },
    )
    assert (
        client.post('/api/v1/workflow/plans', json={"application_ids": [a['id']]}).status_code
        == 200
    )
    assert state(client)['records']['gap'][0]['data']['items'][0]['status'] == 'partial'
    assert patch(client, exam, {"status": "awaiting_result"}).status_code == 200
    assert (
        client.post('/api/v1/workflow/plans', json={"application_ids": [a['id']]}).status_code
        == 200
    )
    assert state(client)['records']['gap'][0]['data']['items'][0]['status'] == 'information_needed'


@pytest.mark.parametrize("role", ["advisor", "teacher"])
def test_new_chat_in_same_scope_preserves_both_threads_and_drafts(client, role):
    state(client)
    first = add(
        client,
        'conversation',
        {
            "role": role,
            "scope": {"type": "workspace"},
            "title": "First topic",
            "draft": "Unsent first question",
        },
    )
    second = add(
        client,
        'conversation',
        {
            "role": role,
            "scope": {"type": "workspace"},
            "title": "Second topic",
            "draft": "Unsent second question",
        },
    )
    assert first['id'] != second['id']
    assert patch(client, second, {"draft": "Edited second draft"}).status_code == 200
    restored = {r['id']: r['data'] for r in state(client)['records']['conversation']}
    assert restored[first['id']]['draft'] == 'Unsent first question'
    assert restored[second['id']]['draft'] == 'Edited second draft'


def test_new_chat_does_not_inherit_previous_messages_or_memory(client, monkeypatch):
    state(client)
    contexts = []

    async def fake(context, schema, **kwargs):
        contexts.append(context)
        return (
            {
                "reply": "A separate reply",
                "memory_summary": "Only this thread's memory",
                "questions": [],
                "directions": [],
                "actions": [],
                "sources": [],
            },
            {},
            'end_turn',
        )

    monkeypatch.setattr(runs, 'model_json', fake)
    first = add(
        client,
        'conversation',
        {
            "role": "advisor",
            "scope": {"type": "workspace"},
            "title": "First topic",
            "draft": "First question",
        },
    )
    assert (
        operation(client, 'advisor', {"conversation_id": first['id'], "text": "First topic only"})[
            'status'
        ]
        == 'succeeded'
    )
    second = add(
        client,
        'conversation',
        {
            "role": "advisor",
            "scope": {"type": "workspace"},
            "title": "Second topic",
            "draft": "Second question",
        },
    )
    assert (
        operation(
            client, 'advisor', {"conversation_id": second['id'], "text": "Second topic only"}
        )['status']
        == 'succeeded'
    )
    assert contexts[1]['conversation_memory'] == ''
    assert [m['content'] for m in contexts[1]['messages']] == ['Second topic only']
    saved = state(client)
    threads = {r['id']: r['data'] for r in saved['records']['conversation']}
    assert threads[first['id']]['summary'] == "Only this thread's memory"
    assert threads[first['id']]['draft'] == threads[second['id']]['draft'] == ''
    messages = saved['records']['message']
    assert len([m for m in messages if m['data']['conversation_id'] == first['id']]) == 2
    assert len([m for m in messages if m['data']['conversation_id'] == second['id']]) == 2
