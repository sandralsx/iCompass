"""File structure and partial extraction regressions; no real model or private files."""

import base64
import io
from unittest.mock import Mock

import pytest
from docx import Document
from docx.oxml import parse_xml
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app.workflow_files import extract_content
from app.resume_import import has_experience_section
from .test_background_editor import client as client, payload
from .test_resume_import import parse_resume, nullable_experience


def boxed_docx(*, alternate=False):
    document = Document()
    run = document.add_paragraph().add_run()
    textbox = '<w:txbxContent><w:p><w:r><w:t>New internship</w:t></w:r></w:p><w:p><w:r><w:t>Built a prototype.</w:t></w:r></w:p></w:txbxContent>'
    content = (
        '<mc:AlternateContent><mc:Choice Requires="wps"><w:drawing>'
        + textbox
        + '</w:drawing></mc:Choice><mc:Fallback><w:pict>'
        + textbox
        + '</w:pict></mc:Fallback></mc:AlternateContent>'
        if alternate
        else '<w:drawing>' + textbox + '</w:drawing>'
    )
    run._r.append(
        parse_xml(
            '<w:r xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
            'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006">'
            + content
            + '</w:r>'
        )
    )
    nested = document.add_table(1, 1).cell(0, 0).add_table(1, 1)
    nested.cell(0, 0).text = 'Nested research project'
    document.sections[0].header.paragraphs[0].text = 'Header education'
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


@pytest.mark.parametrize('alternate', [False, True])
def test_docx_textboxes_nested_tables_and_header_read_once(alternate):
    text = extract_content(boxed_docx(alternate=alternate), '.docx')[0]['text']
    assert text.count('New internship') == 1
    assert text.count('Built a prototype.') == 1
    assert 'Nested research project' in text and 'Header education' in text


def test_empty_docx_fails_before_any_model_call(client, monkeypatch):
    from app import workflow_runs as runs

    model = Mock(side_effect=AssertionError('Must not send empty input'))
    monkeypatch.setattr(runs, 'model_json', model)
    monkeypatch.setenv('DEEPSEEK_API_KEY', 'fixture-not-live')
    buffer = io.BytesIO()
    Document().save(buffer)
    file = client.post(
        '/api/v1/workflow/files',
        json={
            'filename': 'empty.docx',
            'content_base64': base64.b64encode(buffer.getvalue()).decode(),
            'purpose': 'resume',
        },
    ).json()
    run = client.post(
        '/api/v1/workflow/runs', json={'kind': 'parse', 'data': {'file_id': file['id']}}
    ).json()
    finished = client.get('/api/v1/workflow/runs/' + run['id']).json()
    assert finished['status'] == 'failed' and '没有可读取文字' in finished['error']
    model.assert_not_called()


def pdf_bytes(text):
    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    font = DictionaryObject(
        {
            NameObject('/Type'): NameObject('/Font'),
            NameObject('/Subtype'): NameObject('/Type1'),
            NameObject('/BaseFont'): NameObject('/Helvetica'),
        }
    )
    page[NameObject('/Resources')] = DictionaryObject(
        {NameObject('/Font'): DictionaryObject({NameObject('/F1'): writer._add_object(font)})}
    )
    stream = DecodedStreamObject()
    escaped = text.replace('\\', '\\\\').replace('(', '\\(').replace(')', '\\)')
    stream.set_data(('BT /F1 10 Tf 10 700 Td (' + escaped + ') Tj ET').encode('ascii'))
    page[NameObject('/Contents')] = writer._add_object(stream)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def test_pdf_keeps_late_experience_after_twenty_thousand_characters():
    text = 'Education and courses. ' * 1100 + 'LATE_INTERNSHIP Built a new prototype.'
    pages = extract_content(pdf_bytes(text), '.pdf')
    assert len(pages[0]['text']) > 20000 and 'LATE_INTERNSHIP' in pages[0]['text']


@pytest.mark.parametrize('extension', ['.txt', '.docx', '.pdf'])
def test_oversize_text_rejected_instead_of_silently_cut(extension):
    text = 'x' * 150001
    if extension == '.pdf':
        raw = pdf_bytes(text)
    elif extension == '.docx':
        document = Document()
        document.add_paragraph(text)
        buffer = io.BytesIO()
        document.save(buffer)
        raw = buffer.getvalue()
    else:
        raw = text.encode()
    with pytest.raises(ValueError, match='超过处理范围'):
        extract_content(raw, extension)


@pytest.mark.parametrize(
    'heading', ['EXPERIENCE', 'RESEARCH & PROJECT EXPERIENCE', '校园经历', '实习经历']
)
def test_more_resume_section_headings_recognized(heading):
    assert has_experience_section([{'text': heading + '\nExample internship'}])


def test_partial_first_pass_gets_missing_experience_without_duplicate(client, monkeypatch):
    calls = []
    first = nullable_experience()
    second = {
        **nullable_experience(),
        'title': 'New internship',
        'description': 'Built another tool.',
        'quote': 'Built another tool.',
    }

    async def model(context, *args, **kwargs):
        calls.append(context)
        entries = [first] if len(calls) == 1 else [first, second]
        return (
            {'fields': [], 'experiences': entries, 'unknowns': []},
            {'input_tokens': 5},
            'end_turn',
        )

    run, extraction, state = parse_resume(
        client,
        monkeypatch,
        model,
        'PROJECT EXPERIENCE\nExample project\nBuilt a prototype with a team.\nNew internship\nBuilt another tool.',
    )
    assert len(calls) == 2 and run['usage']['input_tokens'] == 10
    assert [e['title'] for e in extraction['experiences']] == ['Example project', 'New internship']
    assert extraction['review']['first_pass_experiences'] == 1
    assert extraction['review']['experience_review_attempted']
    assert not state['records'].get('experience')

    form = payload(client)
    form['records'] = [
        {'kind': 'experience', 'data': {**e, 'confirmed': True}} for e in extraction['experiences']
    ]
    saved = client.post('/api/v1/workflow/background/save', json=form)
    assert saved.status_code == 200, saved.text
    restored = client.get('/api/v1/workflow/state').json()
    assert len(restored['records']['experience']) == 2


def test_review_failure_preserves_first_pass_and_marks_partial(client, monkeypatch):
    calls = []

    async def model(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise ValueError('synthetic failure')
        return (
            {'fields': [], 'experiences': [nullable_experience()], 'unknowns': []},
            {},
            'end_turn',
        )

    run, extraction, _ = parse_resume(client, monkeypatch, model)
    assert len(calls) == 2 and len(extraction['experiences']) == 1
    assert run['status'] == 'partial' and run['result']['manual_review']
    assert extraction['review']['experience_review_failed']


def test_review_cannot_drop_first_pass_experience(client, monkeypatch):
    calls = []

    async def model(*args, **kwargs):
        calls.append(1)
        entries = [nullable_experience()] if len(calls) == 1 else []
        return {'fields': [], 'experiences': entries, 'unknowns': []}, {}, 'end_turn'

    _, extraction, _ = parse_resume(client, monkeypatch, model)
    assert len(calls) == 2 and len(extraction['experiences']) == 1
