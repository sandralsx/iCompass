"""Shared public catalogue, separate from all personal workspaces.
Official facts and explicitly labelled third-party references use separate tables.
"""

import copy
import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from sqlalchemy import JSON, ForeignKey, String, Text, UniqueConstraint, select, inspect, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from .database import make_database

COUNTRY_ALIASES = json.loads(
    Path(__file__).with_name("country_aliases.json").read_text(encoding="utf-8")
)

IDENTITY_DAYS = 180
REQUIREMENTS_DAYS = 7


def stamp():
    return datetime.now(timezone.utc).isoformat()


def expiry(days):
    return (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()


def canonical(url):
    return str(url).split('#')[0].rstrip('/')


def key(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def fresh(value):
    return bool(value) and value > stamp()


def country_code(value):
    aliases = {
        '美国': 'US',
        'united states': 'US',
        'united states of america': 'US',
        'usa': 'US',
        '英国': 'GB',
        'uk': 'GB',
        'united kingdom': 'GB',
        '加拿大': 'CA',
        '中国香港': 'HK',
        'hong kong': 'HK',
        '中国澳门': 'MO',
        '澳门': 'MO',
        'macao': 'MO',
        'macau': 'MO',
        '法国': 'FR',
        'france': 'FR',
        '日本': 'JP',
        'japan': 'JP',
        '韩国': 'KR',
        'korea': 'KR',
        '新西兰': 'NZ',
        'new zealand': 'NZ',
        '瑞士': 'CH',
        'switzerland': 'CH',
        '爱尔兰': 'IE',
        'ireland': 'IE',
        '德国': 'DE',
        'germany': 'DE',
        '荷兰': 'NL',
        'netherlands': 'NL',
        '澳大利亚': 'AU',
        'australia': 'AU',
        '新加坡': 'SG',
        'singapore': 'SG',
    }
    text = str(value).strip()
    return aliases.get(
        text.casefold(),
        COUNTRY_ALIASES.get(text.casefold(), text.upper() if len(text) == 2 else text),
    )


def query_spec(preferences):
    return {
        'countries': sorted(
            {
                country_code(c)
                for c in preferences.get('countries', [])
                if c not in {'OTHER', 'UNDECIDED'}
            }
        ),
        'excluded': sorted(country_code(c) for c in preferences.get('excluded_countries', [])),
        'directions': sorted(
            {str(x).strip().casefold() for x in preferences.get('directions', []) if str(x).strip()}
        ),
        'degree': 'masters',
    }


SEARCH_ALIASES = {
    '计算机': 'computer',
    '计算机科学': 'computer science',
    'cs': 'computer science',
    'mscs': 'computer science',
    '软工': 'software engineering',
    '软件工程': 'software engineering',
    '数据科学': 'data science',
    'ds': 'data science',
    '人工智能': 'artificial intelligence',
    'ai': 'artificial intelligence',
    '人机交互': 'human computer interaction',
    '金融': 'finance',
    '商科': 'business',
    'cmu': 'carnegie mellon',
    'uiuc': 'illinois',
    'georgia tech': 'georgia',
    'gatech': 'georgia',
}


def search_term(value):
    word = str(value).strip().casefold()
    return SEARCH_ALIASES.get(word, word)


def matches(data, preferences, q=''):
    spec = query_spec(preferences)
    country = country_code(data.get('country', ''))
    if country in spec['excluded'] or (spec['countries'] and country not in spec['countries']):
        return False
    hay = ' '.join(
        str(data.get(k, '')) for k in ['title', 'university', 'degree', 'topics', 'city', 'country']
    ).casefold()
    terms = [search_term(t) for t in spec['directions']]
    if terms and not any(t in hay for t in terms):
        return False
    keyword = search_term(q)
    return not keyword or keyword in hay or country_code(q) == country


class CatalogBase(DeclarativeBase):
    pass


class CatalogUniversity(CatalogBase):
    __tablename__ = 'catalog_universities'
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(250), index=True)
    country: Mapped[str] = mapped_column(String(100), index=True)
    domain: Mapped[str] = mapped_column(String(250), index=True)


class CatalogProgram(CatalogBase):
    __tablename__ = 'catalog_programs'
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    university_id: Mapped[str] = mapped_column(ForeignKey('catalog_universities.id'), index=True)
    title: Mapped[str] = mapped_column(String(300), index=True)
    degree: Mapped[str] = mapped_column(String(80))
    city: Mapped[str] = mapped_column(String(160), default='')
    program_country: Mapped[str] = mapped_column(String(100), default='')
    official_url: Mapped[str] = mapped_column(String(2000), unique=True)
    topics: Mapped[str] = mapped_column(Text, default='')
    checked_at: Mapped[str] = mapped_column(String(40))
    expires_at: Mapped[str] = mapped_column(String(40))
    verification: Mapped[str] = mapped_column(String(40))


class CatalogField(CatalogBase):
    __tablename__ = 'catalog_fields'
    __table_args__ = (UniqueConstraint('program_id', 'field_key', 'cycle'),)
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    program_id: Mapped[str] = mapped_column(ForeignKey('catalog_programs.id'), index=True)
    field_key: Mapped[str] = mapped_column(String(100))
    cycle: Mapped[str] = mapped_column(String(200))
    value: Mapped[dict] = mapped_column(JSON)
    source_urls: Mapped[list] = mapped_column(JSON)
    quote: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(30))
    checked_at: Mapped[str] = mapped_column(String(40))
    expires_at: Mapped[str] = mapped_column(String(40))


class CatalogSnapshot(CatalogBase):
    __tablename__ = 'catalog_requirement_snapshots'
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    program_id: Mapped[str] = mapped_column(ForeignKey('catalog_programs.id'), index=True)
    cycle: Mapped[str] = mapped_column(String(200))
    payload: Mapped[dict] = mapped_column(JSON)
    checked_at: Mapped[str] = mapped_column(String(40))
    expires_at: Mapped[str] = mapped_column(String(40))


class CatalogSearch(CatalogBase):
    __tablename__ = 'catalog_search_cache'
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    program_ids: Mapped[list] = mapped_column(JSON)
    checked_at: Mapped[str] = mapped_column(String(40))
    expires_at: Mapped[str] = mapped_column(String(40))


class CatalogReference(CatalogBase):
    """Third-party public directory data, never promoted to verified official facts."""

    __tablename__ = 'catalog_references'
    id: Mapped[str] = mapped_column(String(100), primary_key=True)
    kind: Mapped[str] = mapped_column(String(30), index=True)
    country: Mapped[str] = mapped_column(String(100), index=True)
    search_text: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict] = mapped_column(JSON)
    checked_at: Mapped[str] = mapped_column(String(40))


class CatalogReferenceDetail(CatalogBase):
    """Full local source records loaded on demand, outside search responses."""

    __tablename__ = 'catalog_reference_details'
    id: Mapped[str] = mapped_column(ForeignKey('catalog_references.id'), primary_key=True)
    capture_id: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict] = mapped_column(JSON)
    checked_at: Mapped[str] = mapped_column(String(40))


class CatalogRanking(CatalogBase):
    __tablename__ = 'catalog_rankings'
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    university_id: Mapped[str] = mapped_column(ForeignKey('catalog_universities.id'), index=True)
    edition: Mapped[int] = mapped_column(index=True)
    system: Mapped[str] = mapped_column(String(60))
    scope: Mapped[str] = mapped_column(String(40), index=True)
    subject: Mapped[str] = mapped_column(String(250), default='')
    rank_display: Mapped[str] = mapped_column(String(60))
    rank_min: Mapped[int | None] = mapped_column(nullable=True)
    rank_max: Mapped[int | None] = mapped_column(nullable=True)
    source_file: Mapped[str] = mapped_column(String(250))
    status: Mapped[str] = mapped_column(String(40), default='imported_needs_review')


def university_name(value):
    value = re.sub(r'\([^)]*\)', '', value.casefold()).replace(' at ', ' ')
    return re.sub(r'[^a-z0-9]', '', value)


class CatalogCheck(CatalogBase):
    __tablename__ = 'catalog_page_checks'
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    page_hash: Mapped[str] = mapped_column(String(64), default='')
    checked_at: Mapped[str] = mapped_column(String(40))


class ProgramCatalog:
    def __init__(self, url, seed=True):
        if url.startswith('sqlite:///'):
            Path(url.removeprefix('sqlite:///')).parent.mkdir(parents=True, exist_ok=True)
        self.engine, self.factory = make_database(url)
        CatalogBase.metadata.create_all(self.engine)
        if 'program_country' not in {
            column['name'] for column in inspect(self.engine).get_columns('catalog_programs')
        }:
            with self.engine.begin() as connection:
                connection.execute(
                    text(
                        "ALTER TABLE catalog_programs ADD COLUMN program_country VARCHAR(100) NOT NULL DEFAULT ''"
                    )
                )
        if seed:
            for raw in json.loads(
                Path(__file__).with_name('program_catalog_seed.json').read_text(encoding='utf-8')
            ):
                self.put(raw, verification='official_directory', checked_at=raw['checked_at'])
            if os.getenv('ICOMPASS_DEMO_CATALOG') == '1':
                for item in json.loads(
                    Path(__file__).with_name('demo_reference_seed.json').read_text(encoding='utf-8')
                ):
                    if self.reference(item['rid']) is None:
                        self.put_reference(item['rid'], 'program', item['entry'])

    def put_reference(self, rid, kind, data):
        with self.factory() as session:
            row = session.get(CatalogReference, rid)
            if not row:
                row = CatalogReference(
                    id=rid, kind=kind, country='', search_text='', payload={}, checked_at=stamp()
                )
                session.add(row)
            row.kind = kind
            row.payload = {**row.payload, **copy.deepcopy(data)}
            row.country = data.get('country', row.country)
            row.search_text = ' '.join(
                str(row.payload.get(k, ''))
                for k in ['title', 'title_zh', 'university', 'university_zh', 'topics', 'city']
            ).casefold()
            row.checked_at = stamp()
            session.commit()

    def reference(self, rid):
        with self.factory() as session:
            row = session.get(CatalogReference, rid)
            return copy.deepcopy(row.payload) if row else None

    def reference_detail(self, rid):
        with self.factory() as session:
            row = session.get(CatalogReferenceDetail, rid)
            return copy.deepcopy(row.payload) if row else None

    def put_reference_batch(self, items):
        ids = [item['id'] for item in items]
        with self.factory() as session:
            rows = {
                row.id: row
                for row in session.scalars(
                    select(CatalogReference).where(CatalogReference.id.in_(ids))
                )
            }
            details = {
                row.id: row
                for row in session.scalars(
                    select(CatalogReferenceDetail).where(CatalogReferenceDetail.id.in_(ids))
                )
            }
            for item in items:
                row = rows.get(item['id'])
                if row is None:
                    row = CatalogReference(
                        id=item['id'],
                        kind=item['kind'],
                        country='',
                        search_text='',
                        payload={},
                        checked_at=stamp(),
                    )
                    session.add(row)
                row.payload = {**row.payload, **item['entry']}
                row.country = row.payload.get('country', '')
                row.search_text = ' '.join(
                    str(row.payload.get(k, ''))
                    for k in ['title', 'title_zh', 'university', 'university_zh', 'topics', 'city']
                ).casefold()
                row.checked_at = stamp()
            session.flush()
            for item in items:
                if not item.get('detail'):
                    continue
                detail = details.get(item['id'])
                if detail and detail.capture_id == item['capture_id']:
                    continue
                if detail is None:
                    detail = CatalogReferenceDetail(
                        id=item['id'], capture_id='', payload={}, checked_at=stamp()
                    )
                    session.add(detail)
                detail.capture_id = item['capture_id']
                detail.payload = item['detail']
                detail.checked_at = item['detail']['captured_at']
            session.commit()

    def references(self, preferences, q='', limit=30, university=''):
        from sqlalchemy import or_

        spec = query_spec(preferences)
        with self.factory() as session:
            query = select(CatalogReference).where(CatalogReference.kind == 'program')
            if spec['countries']:
                query = query.where(CatalogReference.country.in_(spec['countries']))
            if spec['excluded']:
                query = query.where(CatalogReference.country.not_in(spec['excluded']))
            if spec['directions']:
                query = query.where(
                    or_(
                        *[
                            CatalogReference.search_text.contains(search_term(t))
                            for t in spec['directions']
                        ]
                    )
                )
            if q.strip():
                country_query = country_code(q)
                if (
                    country_query in set(COUNTRY_ALIASES.values())
                    and q.strip().casefold() not in SEARCH_ALIASES
                ):
                    query = query.where(CatalogReference.country == country_query)
                else:
                    query = query.where(CatalogReference.search_text.contains(search_term(q)))
            if university.strip():
                query = query.where(
                    CatalogReference.payload['university'].as_string().icontains(university.strip())
                )
            return [
                copy.deepcopy(row.payload)
                for row in session.scalars(query.order_by(CatalogReference.id).limit(limit))
            ]

    def put(self, data, verification='live_official', checked_at=None):
        url = canonical(data['official_url'])
        pid = key(url)
        uid = key(data.get('official_domain') or data.get('domain') or data['university'])
        with self.factory() as s:
            uni = s.get(CatalogUniversity, uid) or s.scalar(
                select(CatalogUniversity).where(CatalogUniversity.name == data['university'])
            )
            if uni:
                uid = uni.id
            if not uni:
                uni = CatalogUniversity(
                    id=uid,
                    name=data['university'],
                    country=country_code(data.get('country', '')),
                    domain=data.get('official_domain', data.get('domain', '')),
                )
                s.add(uni)
                s.flush()
            row = s.get(CatalogProgram, pid)
            if row and verification == 'official_directory':
                return pid
            observed = checked_at or stamp()
            until = (datetime.fromisoformat(observed) + timedelta(days=IDENTITY_DAYS)).isoformat()
            if not row:
                row = CatalogProgram(
                    id=pid,
                    university_id=uid,
                    title=data['title'],
                    degree=data.get('degree', '硕士'),
                    city=data.get('city', ''),
                    program_country=country_code(data.get('country', '')),
                    official_url=url,
                    topics=str(data.get('topics', data['title'])),
                    checked_at=observed,
                    expires_at=until,
                    verification=verification,
                )
                s.add(row)
            else:
                row.checked_at = observed
                row.expires_at = until
                row.verification = verification
                if data.get('country'):
                    row.program_country = country_code(data['country'])
            s.commit()
            return pid

    def import_rankings(self, path):
        import sqlite3
        from sqlalchemy import insert, func

        path = Path(path)
        if not path.is_file():
            return 0
        with self.factory() as s:
            if s.scalar(select(func.count()).select_from(CatalogRanking)):
                return 0
            with sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True) as source:
                source.row_factory = sqlite3.Row
                rows = [dict(r) for r in source.execute('SELECT * FROM rankings')]
            universities = {
                university_name(u.name): u.id for u in s.scalars(select(CatalogUniversity))
            }
            rankings = []
            for row in rows:
                name = university_name(row['university'])
                uid = universities.get(name)
                if not uid:
                    uid = key(['qs', name])
                    universities[name] = uid
                    s.add(
                        CatalogUniversity(
                            id=uid,
                            name=row['university'],
                            country=country_code(row['country_region']),
                            domain='',
                        )
                    )
                rankings.append(
                    {
                        'id': key(['qs', row['id']]),
                        'university_id': uid,
                        'edition': int(row['edition']),
                        'system': row['ranking_system'],
                        'scope': row['scope'],
                        'subject': row.get('subject') or '',
                        'rank_display': str(row.get('rank_display') or ''),
                        'rank_min': row.get('rank_min'),
                        'rank_max': row.get('rank_max'),
                        'source_file': Path(row['source_file']).name,
                        'status': 'imported_needs_review',
                    }
                )
            s.flush()
            s.execute(insert(CatalogRanking), rankings)
            s.commit()
            return len(rankings)

    def institution(self, domain):
        with self.factory() as s:
            uni = s.scalar(select(CatalogUniversity).where(CatalogUniversity.domain == domain))
            return {'name': uni.name, 'country': uni.country, 'domain': uni.domain} if uni else None

    def university_index(self, preferences, q='', limit=30):
        spec = query_spec(preferences)
        with self.factory() as s:
            query = select(CatalogUniversity).order_by(CatalogUniversity.name)
            if spec['countries']:
                query = query.where(CatalogUniversity.country.in_(spec['countries']))
            if q:
                query = query.where(CatalogUniversity.name.ilike('%' + q[:200] + '%'))
            if spec['excluded']:
                query = query.where(CatalogUniversity.country.not_in(spec['excluded']))
            result = [
                {'name': r.name, 'country': r.country, 'domain': r.domain}
                for r in s.scalars(query.limit(limit))
            ]
            refs = select(CatalogReference).where(CatalogReference.kind == 'university')
            if spec['countries']:
                refs = refs.where(CatalogReference.country.in_(spec['countries']))
            if spec['excluded']:
                refs = refs.where(CatalogReference.country.not_in(spec['excluded']))
            if q:
                refs = refs.where(CatalogReference.search_text.contains(q.strip().casefold()))
            names = {r['name'].casefold() for r in result}
            for row in s.scalars(refs.order_by(CatalogReference.id).limit(limit)):
                entry = row.payload
                name = entry.get('university') or entry.get('university_zh')
                if name and name.casefold() not in names:
                    result.append(
                        {
                            'id': row.id,
                            'name': name,
                            'name_zh': entry.get('university_zh', ''),
                            'country': row.country,
                            'domain': '',
                            'source_url': entry['source_url'],
                        }
                    )
                    names.add(name.casefold())
            return result[:limit]

    def data(self, pid):
        with self.factory() as s:
            row = s.get(CatalogProgram, pid)
            if not row:
                return None
            uni = s.get(CatalogUniversity, row.university_id)
            requirements_stale = any(
                not fresh(snapshot.expires_at)
                for snapshot in s.scalars(
                    select(CatalogSnapshot).where(CatalogSnapshot.program_id == pid)
                )
            )
            return {
                'requirements_stale': requirements_stale,
                'id': pid,
                'university': uni.name,
                'title': row.title,
                'degree': row.degree,
                'country': row.program_country or uni.country,
                'city': row.city,
                'official_url': row.official_url,
                'official_domain': uni.domain,
                'topics': row.topics,
                'checked_at': row.checked_at,
                'expires_at': row.expires_at,
                'verification': row.verification,
            }

    def list(self, preferences, q=''):
        with self.factory() as s:
            ids = list(s.scalars(select(CatalogProgram.id).order_by(CatalogProgram.title)))
        return [d for pid in ids if (d := self.data(pid)) and matches(d, preferences, q)]

    def metadata(self):
        from sqlalchemy import func

        with self.factory() as s:
            return {
                'reference_programs': s.scalar(
                    select(func.count())
                    .select_from(CatalogReference)
                    .where(CatalogReference.kind == 'program')
                ),
                'reference_universities': s.scalar(
                    select(func.count())
                    .select_from(CatalogReference)
                    .where(CatalogReference.kind == 'university')
                ),
                'reference_import': self.reference('compass-import-status'),
                'universities': s.scalar(
                    select(func.count(CatalogProgram.university_id.distinct()))
                ),
                'university_index': s.scalar(select(func.count()).select_from(CatalogUniversity)),
                'ranking_records': s.scalar(select(func.count()).select_from(CatalogRanking)),
                'programs': s.scalar(select(func.count()).select_from(CatalogProgram)),
                'coverage': '已核对的部分项目，并非完整全球项目清单',
                'identity_ttl_days': IDENTITY_DAYS,
                'requirements_ttl_days': REQUIREMENTS_DAYS,
                'storage': self.engine.dialect.name,
            }

    def search_key(self, preferences, n, university='', query=''):
        return key(
            {
                'query': query_spec(preferences),
                'n': n,
                'university': university,
                'keyword': query.strip().casefold(),
                'schema': 1,
            }
        )

    def cached_search(self, cache_key):
        with self.factory() as s:
            row = s.get(CatalogSearch, cache_key)
            return list(row.program_ids) if row and fresh(row.expires_at) else None

    def remember_search(self, cache_key, ids):
        with self.factory() as s:
            row = s.get(CatalogSearch, cache_key)
            if not row:
                row = CatalogSearch(
                    id=cache_key,
                    program_ids=[],
                    checked_at=stamp(),
                    expires_at=expiry(IDENTITY_DAYS),
                )
                s.add(row)
            row.program_ids = list(dict.fromkeys(ids))
            row.checked_at = stamp()
            row.expires_at = expiry(IDENTITY_DAYS if ids else 0.25)
            s.commit()

    def snapshot(self, url, cycle):
        with self.factory() as s:
            row = s.get(CatalogSnapshot, key([canonical(url), cycle]))
            return copy.deepcopy(row.payload) if row and fresh(row.expires_at) else None

    def remember_snapshot(self, url, cycle, payload):
        pid = key(canonical(url))
        with self.factory() as s:
            if not s.get(CatalogProgram, pid):
                return
            sid = key([canonical(url), cycle])
            row = s.get(CatalogSnapshot, sid)
            if not row:
                row = CatalogSnapshot(
                    id=sid,
                    program_id=pid,
                    cycle=cycle,
                    payload={},
                    checked_at=stamp(),
                    expires_at=expiry(REQUIREMENTS_DAYS),
                )
                s.add(row)
            row.payload = copy.deepcopy(payload)
            row.checked_at = stamp()
            row.expires_at = expiry(REQUIREMENTS_DAYS)
            for field, cell in payload['program'].get('fields', {}).items():
                fid = key([pid, field, cycle])
                fact = s.get(CatalogField, fid)
                if not fact:
                    fact = CatalogField(
                        id=fid,
                        program_id=pid,
                        field_key=field,
                        cycle=cycle,
                        value={},
                        source_urls=[],
                        quote='',
                        status='needs_review',
                        checked_at=stamp(),
                        expires_at=expiry(REQUIREMENTS_DAYS),
                    )
                    s.add(fact)
                fact.value = {'value': cell.get('value')}
                fact.source_urls = cell.get('source_ids', [])
                fact.quote = cell.get('quote', '')
                fact.status = 'needs_review'
                fact.checked_at = stamp()
                fact.expires_at = expiry(REQUIREMENTS_DAYS)
            s.commit()

    async def revalidate_due(self, fetch, limit=3):
        # Re-read expired official pages; never invent or silently refresh a requirement.
        with self.factory() as s:
            ids = {r.id for r in s.scalars(select(CatalogProgram)) if not fresh(r.expires_at)}
            ids.update(
                r.program_id for r in s.scalars(select(CatalogSnapshot)) if not fresh(r.expires_at)
            )
        with self.factory() as s:
            checks = {row.id: row.checked_at for row in s.scalars(select(CatalogCheck))}
        checked = 0
        changed = 0
        issues = []
        for pid in sorted(ids, key=lambda item: checks.get(item, ''))[:limit]:
            entry = self.data(pid)
            try:
                page = await fetch(entry['official_url'], entry['official_domain'])
            except Exception:
                with self.factory() as s:
                    check = s.get(CatalogCheck, pid)
                    if check:
                        check.checked_at = stamp()
                    else:
                        s.add(CatalogCheck(id=pid, page_hash='', checked_at=stamp()))
                    s.commit()
                issues.append(
                    {'program_id': pid, 'error': '官网暂不可读取，保留原记录并继续标为待更新。'}
                )
                continue
            with self.factory() as s:
                row = s.get(CatalogProgram, pid)
                snapshots = list(
                    s.scalars(select(CatalogSnapshot).where(CatalogSnapshot.program_id == pid))
                )
                previous = next(
                    (
                        source.get('text', '')
                        for snapshot in reversed(snapshots)
                        for source in snapshot.payload.get('sources', [])
                        if canonical(source.get('url', '')) == canonical(entry['official_url'])
                    ),
                    None,
                )
                check = s.get(CatalogCheck, pid)
                previous_hash = (
                    check.page_hash
                    if check and check.page_hash
                    else key(previous)
                    if previous is not None
                    else None
                )
                if previous_hash is not None and previous_hash != key(page['text']):
                    changed += 1
                    for snapshot in snapshots:
                        snapshot.expires_at = stamp()
                    row.verification = 'official_page_changed'
                # Identity may be refreshed only when the real page still names this exact degree.
                normalize = lambda text: re.sub(r'\s+', ' ', text).strip().casefold()
                if normalize(row.title) in normalize(page['text']):
                    row.checked_at = stamp()
                    row.expires_at = expiry(IDENTITY_DAYS)
                else:
                    row.verification = 'needs_review'
                if check:
                    check.page_hash = key(page['text'])
                    check.checked_at = stamp()
                else:
                    s.add(CatalogCheck(id=pid, page_hash=key(page['text']), checked_at=stamp()))
                s.commit()
                checked += 1
        return {'checked': checked, 'changed': changed, 'issues': issues}

    def expire_due(self):
        # Expiry is evaluated on every read. This is also exposed to the maintenance CLI.
        with self.factory() as s:
            return {
                'identities_due': sum(
                    not fresh(r.expires_at) for r in s.scalars(select(CatalogProgram))
                ),
                'requirements_due': sum(
                    not fresh(r.expires_at) for r in s.scalars(select(CatalogSnapshot))
                ),
            }

    def close(self):
        self.engine.dispose()


def cycle_key(preferences):
    return json.dumps(
        sorted(
            [
                (w.get('year') or 0, w.get('term', 'undecided'), w.get('month') or 0)
                for w in preferences.get('windows', [])
            ]
        ),
        separators=(',', ':'),
    )


def program_data(entry):
    from .workflow_schemas import ProgramData

    return ProgramData(
        university=entry['university'],
        title=entry['title'],
        degree=entry['degree'],
        country=entry['country'],
        city=entry['city'],
        official_url=entry['official_url'],
        official_domain=entry['official_domain'],
        domain_status='known_official',
        catalog_info={
            'catalog_id': entry['id'],
            'identity_checked_at': entry['checked_at'],
            'identity_expires_at': entry['expires_at'],
            'identity_stale': not fresh(entry['expires_at'])
            or entry['verification'] == 'needs_review',
            'verification': entry['verification'],
            'source_url': entry['official_url'],
            'requirements_stale': entry.get('requirements_stale', False),
        },
    ).model_dump(mode='json')


def attach_program(session, entry):
    from .workflow_store import records, create

    prior = next(
        (
            r
            for r in records(session, 'program')
            if canonical(r.data['official_url']) == canonical(entry['official_url'])
        ),
        None,
    )
    if prior:
        return prior
    return create(session, 'program', program_data(entry), reason='public_catalog_opened')


def public_snapshot(session, program, field_keys=(), intake_ids=(), document_ids=(), source_ids=()):
    from .workflow_store import records

    sources = {
        r.id: r.data
        for r in records(session, 'source')
        if r.id in source_ids and r.data.get('origin') == 'web' and r.data.get('retrieved')
    }
    if not sources:
        return None

    def remap(value):
        if isinstance(value, list):
            return [remap(x) for x in value]
        if not isinstance(value, dict):
            return value
        result = {
            k: remap(v)
            for k, v in value.items()
            if k not in {'application_id', 'program_id', 'intake_id'}
        }
        if 'source_ids' in result:
            result['source_ids'] = [sources[x]['url'] for x in value['source_ids'] if x in sources]
        return result

    safe = {
        k: copy.deepcopy(program.data[k])
        for k in ['fields', 'requirements', 'source_ids', 'researched_at', 'research_revision']
        if k in program.data
    }
    safe['catalog_info'] = {
        k: program.data.get('catalog_info', {}).get(k)
        for k in ['materials_checked_at', 'materials_schema_version']
        if program.data.get('catalog_info', {}).get(k) is not None
    }
    safe['fields'] = {
        k: v
        for k, v in safe['fields'].items()
        if k in field_keys and v.get('source_ids') and all(x in sources for x in v['source_ids'])
    }
    safe['requirements'] = [
        r
        for r in safe['requirements']
        if r.get('source_ids') and all(x in sources for x in r['source_ids'])
    ]
    return {
        'program': remap(safe),
        'sources': [copy.deepcopy(v) for v in sources.values()],
        'intakes': [
            remap(r.data)
            for r in records(session, 'intake')
            if r.id in intake_ids
            and r.data.get('program_id') == program.id
            and r.data.get('source_ids')
            and all(x in sources for x in r.data['source_ids'])
        ],
        'document_requirements': [
            remap(r.data)
            for r in records(session, 'document_requirement')
            if r.id in document_ids
            and r.data.get('program_id') == program.id
            and r.data.get('source_ids')
            and all(x in sources for x in r.data['source_ids'])
        ],
    }


def apply_snapshot(session, program, payload):
    from .workflow_store import create, change, records

    ids = {}
    source_ids = []
    for source in payload['sources']:
        row = create(session, 'source', {**source, 'origin': 'web', 'retrieved': True})
        ids[source['url']] = row.id
        source_ids.append(row.id)

    def remap(value):
        if isinstance(value, list):
            return [remap(x) for x in value]
        if not isinstance(value, dict):
            return value
        result = {k: remap(v) for k, v in value.items()}
        if 'source_ids' in result:
            result['source_ids'] = [ids[x] for x in value['source_ids'] if x in ids]
        return result

    public = remap(payload['program'])
    updated = {
        **program.data,
        'fields': {**program.data.get('fields', {}), **public.get('fields', {})},
        'requirements': public.get('requirements', []),
        'source_ids': list(dict.fromkeys(program.data.get('source_ids', []) + source_ids)),
        'researched_at': public.get('researched_at'),
        'catalog_info': {**program.data.get('catalog_info', {}), **public.get('catalog_info', {})},
        'research_revision': program.data.get('research_revision', 0) + 1,
    }
    change(session, program, updated, reason='official_snapshot_reused')
    intakes = []
    docs = []
    for kind, target in [('intake', intakes), ('document_requirement', docs)]:
        for data in payload['intakes' if kind == 'intake' else 'document_requirements']:
            clean = {**remap(data), 'program_id': program.id}
            comparison_keys = (
                ['year', 'term', 'month', 'label']
                if kind == 'intake'
                else ['type', 'prompt', 'title', 'limit', 'unit']
            )
            existing = next(
                (
                    r
                    for r in records(session, kind)
                    if r.data.get('program_id') == program.id
                    and all(r.data.get(k) == clean.get(k) for k in comparison_keys)
                ),
                None,
            )
            target.append((existing or create(session, kind, clean)).id)
    return {
        'program_id': program.id,
        'field_count': len(public.get('fields', {})),
        'requirement_count': len(public.get('requirements', [])),
        'source_ids': source_ids,
        'intake_ids': intakes,
        'document_requirement_ids': docs,
        'cache_hit': True,
        'note': '复用 7 天内同一申请季的官网资料，仍需核对适用条件。',
    }
