"""Import the user's saved Compass snapshot. No network or account access."""

import json
import sqlite3
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit
from .program_catalog import stamp


def without_html(value):
    if isinstance(value, dict):
        return {
            k: without_html(v)
            for k, v in value.items()
            if k not in {'source_html', 'serialized_source_data'}
        }
    if isinstance(value, list):
        return [without_html(v) for v in value]
    return value


def source_fields(groups):
    return {
        str(f.get('label', '')).strip(): f.get('value', '')
        for f in (groups.get('introduction') or {}).get('fields', [])
        if f.get('label')
    }


def map_record(row):
    kind, sid = row['kind'], row['source_id']
    prefix = 'majr' if kind == 'program' else 'univ'
    if (
        kind not in {'program', 'university'}
        or not str(sid).isdigit()
        or row['source_url'] != f'https://www.compassedu.hk/{prefix}_{sid}'
    ):
        raise ValueError('Invalid Compass source identity')
    index = json.loads(row['index_payload'])
    capture = json.loads(row['payload']) if row['payload'] else None
    if capture and (
        capture.get('source_type') != 'third_party'
        or capture.get('source_id') != sid
        or capture.get('kind') != kind
    ):
        raise ValueError('Capture identity/provenance mismatch')
    if capture and capture.get('access') != 'authenticated':
        capture = None
    groups = capture.get('groups', {}) if capture else {}
    identity = groups.get('identity') or {}
    facts = source_fields(groups)
    entry = {
        **index,
        'id': 'compass-' + sid,
        'source_url': row['source_url'],
        'source_name': '指南者留学',
        'source_type': 'third_party',
        'capture_state': row['state'],
        'imported_at': index.get('imported_at') or stamp(),
        'university': index.get('university')
        or index.get('univ_ename')
        or index.get('univ_name')
        or identity.get('name', ''),
        'university_zh': index.get('university_zh')
        or index.get('univ_name')
        or identity.get('name_zh', ''),
    }
    if kind == 'program':
        entry.update(
            title=identity.get('title')
            or index.get('title')
            or index.get('major_ename')
            or index.get('major_cname', ''),
            title_zh=identity.get('title_zh')
            or index.get('title_zh')
            or index.get('major_cname', ''),
            topics=' '.join(str(t).strip() for t in (index.get('tags') or [])),
            university_source_id=str(
                index.get('univ_col_id') or index.get('university_source_id') or ''
            ),
            department=index.get('cname_schl', ''),
        )
    rid = f'{kind}-compass-{sid}'
    detail = None
    if capture:
        entry.update(
            public_facts=facts,
            details_checked_at=capture['captured_at'],
            detail_id=rid,
            capture_issues=list(capture.get('issues') or []),
        )
        official = facts.get('项目官网')
        if (
            isinstance(official, str)
            and urlsplit(official).scheme in {'http', 'https'}
            and urlsplit(official).hostname
        ):
            entry['official_url'] = official
        detail = without_html(capture)
        detail['capture_state'] = row['state']
        detail['capture_id'] = row['last_capture_id']
        detail['university_detail_id'] = (
            'university-compass-' + entry.get('university_source_id', '')
            if kind == 'program' and entry.get('university_source_id')
            else None
        )
    return {
        'id': rid,
        'kind': kind,
        'entry': entry,
        'detail': detail,
        'capture_id': row['last_capture_id'],
    }


def import_snapshot(catalog, source, progress=None):
    path = Path(source).resolve()
    counts = Counter()
    states = Counter()
    batch = []
    with sqlite3.connect(path.as_uri() + '?mode=ro', uri=True) as db:
        db.row_factory = sqlite3.Row
        for row in db.execute(
            'SELECT e.*,c.payload FROM entities e LEFT JOIN captures c ON c.id=e.last_capture_id ORDER BY e.kind,e.source_id'
        ):
            item = map_record(row)
            batch.append(item)
            counts[item['kind']] += 1
            if item['detail']:
                counts[item['kind'] + '_details'] += 1
            states[row['kind'] + ':' + row['state']] += 1
            if len(batch) >= 100:
                catalog.put_reference_batch(batch)
                batch = []
                if progress:
                    progress(dict(counts))
        if batch:
            catalog.put_reference_batch(batch)
    report = {
        'phase': 'local_snapshot_imported',
        'imported_at': stamp(),
        'counts': dict(counts),
        'source_states': dict(states),
        'source_file': path.name,
    }
    catalog.put_reference('compass-local-import-status', 'job', report)
    return report
