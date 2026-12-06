"""Resumable public Compass directory import; no account, hidden fields or private cases."""

import json, time
from pathlib import Path
from urllib.robotparser import RobotFileParser
from html.parser import HTMLParser
import httpx
from .program_catalog import stamp

BASE = 'https://www.compassedu.hk'
COUNTRIES = {
    7: 'GB',
    9: 'AU',
    10: 'SG',
    11: 'HK',
    12: 'US',
    13: 'MO',
    1205: 'CN',
    1253: 'MY',
}  # Verified published data-value IDs, never UI ordinal IDs.


class PublicFacts(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack = []
        self.items = []
        self.current = None
        self.capture = None
        self.link = ''
        self.locked = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = attrs.get('class', '').split()
        if tag == 'div' and ('project-item' in classes or 'project-web' in classes):
            self.current = {'depth': len(self.stack), 'label': '', 'value': ''}
        if self.current and ('label' in classes or 'value' in classes):
            self.capture = 'label' if 'label' in classes else 'value'
        if self.current and tag == 'a' and 'jump-btn' in classes:
            self.link = attrs.get('href', '')
        if tag not in {'br', 'img', 'input', 'meta', 'link', 'hr', 'source', 'wbr'}:
            self.stack.append(tag)

    def handle_data(self, text):
        if self.current and self.capture:
            self.current[self.capture] += text

    def handle_endtag(self, tag):
        if self.stack and tag in self.stack:
            while self.stack:
                if self.stack.pop() == tag:
                    break
        if self.current and len(self.stack) <= self.current['depth']:
            self.items.append({k: v.strip() for k, v in self.current.items() if k != 'depth'})
            self.current = None
            self.capture = None
        elif self.capture:
            self.capture = None


def public_details(html):
    parser = PublicFacts()
    parser.feed(html)
    values = {x['label']: x['value'] for x in parser.items if x['label'] and x['value']}
    official = next(
        (
            x['value']
            for x in parser.items
            if x['label'] == '项目官网' and x['value'].startswith(('https://', 'http://'))
        ),
        '',
    )
    # Restricted requirements/deadlines and applicant case information are deliberately excluded.
    return {
        'public_facts': {
            k: v
            for k, v in values.items()
            if k
            in {
                '项目时长',
                '项目学费',
                '项目类型',
                '授课方式',
                '学位类型',
                '所属院系',
                '项目官网',
                '入学时间',
            }
        },
        'official_url': official,
        'details_checked_at': stamp(),
        'restricted_sections': ['申请要求', '申请时间'] if '登录后查看申请' in html else [],
    }


def import_compass(catalog, status_path, details=True, pause=0.55):
    status = catalog.reference('compass-import-status') or {
        'phase': 'starting',
        'school_page': 0,
        'program_page': 0,
        'detail_last_id': '',
        'errors': [],
    }

    def save():
        status['updated_at'] = stamp()
        catalog.put_reference('compass-import-status', 'job', status)
        Path(status_path).parent.mkdir(parents=True, exist_ok=True)
        Path(status_path).write_text(
            json.dumps(status, ensure_ascii=False, indent=2), encoding='utf-8'
        )

    from .program_catalog import CatalogUniversity, university_name
    from sqlalchemy import select

    with catalog.factory() as session:
        indexed_countries = {
            university_name(u.name): u.country for u in session.scalars(select(CatalogUniversity))
        }

    def region(item):
        return COUNTRIES.get(item.get('country_id')) or indexed_countries.get(
            university_name(item.get('univ_ename') or item.get('univ_name', '')), ''
        )

    with httpx.Client(
        timeout=35,
        follow_redirects=True,
        trust_env=False,
        headers={
            'User-Agent': 'iCompassResearch/0.5 public programme catalogue; low-rate educational project'
        },
    ) as client:
        robots = client.get(BASE + '/robots.txt')
        robots.raise_for_status()
        policy = RobotFileParser()
        policy.parse(robots.text.splitlines())

        def request(path, data=None):
            if not policy.can_fetch('iCompassResearch', BASE + path):
                raise ValueError('robots.txt disallows ' + path)
            for attempt in range(3):
                try:
                    time.sleep(max(0.5, pause))
                    response = (
                        client.post(BASE + path, data=data)
                        if data is not None
                        else client.get(BASE + path)
                    )
                    if response.status_code in {401, 403, 429}:
                        status['phase'] = 'paused_by_source'
                        status['pause_url'] = BASE + path
                        save()
                        response.raise_for_status()
                    response.raise_for_status()
                    return response
                except (httpx.TimeoutException, httpx.NetworkError):
                    if attempt == 2:
                        raise
                    time.sleep(2**attempt)
                except httpx.HTTPStatusError as error:
                    if error.response.status_code < 500 or attempt == 2:
                        raise
                    time.sleep(2**attempt)

        for kind, path, page_key in [
            ('university', '/v/university/gainList', 'school_page'),
            ('program', '/v/class/gainList', 'program_page'),
        ]:
            status['phase'] = 'index_' + kind
            save()
            page = int(status.get(page_key, 0)) + 1
            while True:
                payload = (
                    {'ctry': '', 'page': page, 'pa': ''}
                    if kind == 'university'
                    else {'id': 0, 'pa': 'p' + str(page)}
                )
                body = request(path, payload).json()
                items = body.get('result', [])
                total = int(body.get('last_page', body.get('pages', 1)))
                status[kind + '_expected'] = int(body.get('countall', body.get('count', 0)))
                for item in items:
                    rid = str(item['id'])
                    record = {
                        'id': 'compass-' + rid,
                        'source_url': BASE
                        + ('/univ_' + rid if kind == 'university' else '/majr_' + rid),
                        'source_name': '指南者留学',
                        'country': region(item),
                        'source_country_id': item.get('country_id'),
                        'university': item.get('univ_ename') or item.get('univ_name', ''),
                        'university_zh': item.get('univ_name', ''),
                        'city': item.get('city', ''),
                        'source_updated_at': item.get('update_time'),
                        'imported_at': stamp(),
                    }
                    if kind == 'program':
                        record.update(
                            title=item.get('major_ename') or item.get('major_cname', ''),
                            title_zh=item.get('major_cname', ''),
                            topics=' '.join(str(t) for t in (item.get('tags') or []) if t),
                            university_source_id=str(item.get('univ_col_id', '')),
                        )
                    catalog.put_reference(kind + '-compass-' + rid, kind, record)
                status[page_key] = page
                save()
                if page >= total or not items:
                    break
                page += 1
        status['index_complete'] = True
        status['phase'] = 'public_details' if details else 'index_complete'
        save()
        if details:
            from .program_catalog import CatalogReference
            from sqlalchemy import select

            with catalog.factory() as session:
                ids = list(
                    session.scalars(
                        select(CatalogReference.id)
                        .where(CatalogReference.kind == 'program')
                        .order_by(CatalogReference.id)
                    )
                )
            for rid in ids:
                record = catalog.reference(rid)
                if record.get('details_checked_at'):
                    continue
                try:
                    detail = public_details(request(record['source_url'].removeprefix(BASE)).text)
                    catalog.put_reference(rid, 'program', {**record, **detail})
                    status['details_completed'] = status.get('details_completed', 0) + 1
                except Exception as error:
                    status['errors'] = [
                        *status.get('errors', []),
                        {'id': rid, 'error': str(error)[:180]},
                    ][-50:]
                    if isinstance(error, httpx.HTTPStatusError) and error.response.status_code in {
                        401,
                        403,
                        429,
                    }:
                        status['phase'] = 'paused_by_source'
                        save()
                        raise
                status['detail_last_id'] = rid
                save()
        status['phase'] = 'complete'
        save()


def reference_preview(entry):
    from .workflow_schemas import ProgramData

    url = entry.get('official_url') or entry['source_url']
    facts = entry.get('public_facts', {})
    values = {
        k: facts[label]
        for label, k in [
            ('项目时长', 'duration'),
            ('项目学费', 'tuition'),
            ('所属院系', 'department'),
            ('入学时间', 'intakes'),
            ('授课方式', 'study_mode'),
        ]
        if facts.get(label)
    }
    return ProgramData(
        university=str(entry.get('university') or entry.get('university_zh') or '待核对学校')[:250],
        title=str(entry.get('title') or entry.get('title_zh') or '待核对项目')[:300],
        country=entry.get('country', ''),
        city=str(entry.get('city') or ''),
        official_url=url,
        domain_status='needs_review',
        reference_data={
            'source_url': entry['source_url'],
            'source_name': entry.get('source_name', '指南者留学'),
            'checked_at': entry.get('details_checked_at', entry.get('imported_at')),
            'fields': values,
            'title_zh': entry.get('title_zh', ''),
            'detail_id': entry.get('detail_id'),
            'capture_state': entry.get('capture_state'),
            'issues': entry.get('capture_issues', []),
        },
        catalog_info={'verification': 'third_party', 'source_url': entry['source_url']},
    ).model_dump(mode='json')


async def open_reference(session, catalog, rid):
    from .workflow_store import create, records
    from .workflow_web import validate_url
    from .advising import institution_domain
    from .workflow_catalog import UNIVERSITIES
    from fastapi import HTTPException

    entry = catalog.reference(rid)
    if not entry:
        raise HTTPException(404, '第三方目录中没有这个项目。')
    if not entry.get('details_checked_at'):
        try:
            async with httpx.AsyncClient(
                timeout=30, trust_env=False, follow_redirects=False
            ) as client:
                response = await client.get(entry['source_url'])
                response.raise_for_status()
                if len(response.content) > 2_500_000:
                    raise ValueError('第三方页面超过读取大小限制。')
                detail = public_details(response.text)
        except (httpx.HTTPError, ValueError):
            raise HTTPException(
                422,
                '该第三方详情目前无法公开读取，尚未加入选校表。可打开目录来源核对，或直接粘贴学校官网项目链接。',
            )
        entry = {**entry, **detail}
        catalog.put_reference(rid, 'program', entry)
    url = entry.get('official_url') or (entry['source_url'] if entry.get('detail_id') else None)
    if not url:
        raise HTTPException(
            422, '该目录没有公开项目官网链接，暂不能自动研究。请从学校官网查找后手动添加。'
        )
    validate_url(url)
    domain = institution_domain(url)
    prior = next(
        (
            p
            for p in records(session, 'program')
            if p.data['official_url'].rstrip('/') == url.rstrip('/')
        ),
        None,
    )
    if prior:
        from .workflow_store import change

        reference = reference_preview(entry)['reference_data']
        if reference != prior.data.get('reference_data'):
            change(
                session,
                prior,
                {**prior.data, 'reference_data': reference},
                reason='local_reference_refreshed',
            )
        return prior
    data = reference_preview(entry)
    data.update(
        official_url=url,
        official_domain=domain,
        domain_status='known_official'
        if any(domain == u['domain'] for u in UNIVERSITIES)
        or domain.endswith(
            (
                '.edu',
                '.ac.uk',
                '.edu.hk',
                '.edu.mo',
                '.edu.sg',
                '.edu.au',
                '.edu.cn',
                '.ac.jp',
                '.ac.kr',
                '.ac.nz',
                '.edu.my',
            )
        )
        else 'needs_review',
        note='第三方目录基础资料；申请要求以随后实际读取的学校官网为准。',
    )
    return create(session, 'program', data, reason='public_reference_opened')
