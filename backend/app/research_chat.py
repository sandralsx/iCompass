"""Public program research. Search terms never contain chat or applicant records."""

import os
from urllib.parse import urlparse
import httpx

TOPICS = {
    'academic': 'admissions academic prerequisites GPA',
    'language': 'English language TOEFL IELTS requirements',
    'tests': 'GRE GMAT requirements',
    'tuition': 'tuition fees',
    'deadlines': 'application deadlines',
    'materials': 'application documents requirements',
    'interview': 'admissions interview experience',
    'curriculum': 'curriculum courses',
    'career': 'graduate careers employment',
    'overview': 'admissions requirements',
}


async def search_public_web(program, topic='overview', *, community=False):
    key = os.getenv('DEEPSEEK_API_KEY', '').strip()
    if not key:
        raise ValueError('未配置搜索服务密钥。')
    # Only public program metadata and a fixed topic may become search terms.
    # In particular, never accept the raw question, profile or model-generated free text.
    title = str(program.get('title', ''))[:60]
    school = str(program.get('university', ''))[:45]
    subject = TOPICS.get(topic, TOPICS['overview'])
    base = (subject + ' ' + school[:28] + ' ' + title[:42])[:104]
    domain = urlparse(program.get('official_url', '')).hostname or ''
    queries = [base[: max(1, 122 - len(domain))] + ' site:' + domain] if domain else [base]
    if community:
        queries += [base[:104] + ' site:zhihu.com', base[:98] + ' site:xiaohongshu.com']
    pages, errors = [], []
    async with httpx.AsyncClient(timeout=45, trust_env=False) as client:
        for term in queries:
            try:
                response = await client.post(
                    'https://api.deepseek.com/v1/tools/search',
                    headers={'Authorization': 'Bearer ' + key},
                    json={'query': term, 'count': 4, 'need_content': True},
                )
                if response.is_error:
                    errors.append(f'搜索暂不可用（HTTP {response.status_code}）')
                    continue
                for item in response.json().get('results', []):
                    url = item.get('url', '')
                    if urlparse(url).scheme not in {'http', 'https'} or any(
                        p['url'] == url for p in pages
                    ):
                        continue
                    host = (urlparse(url).hostname or '').lower()
                    official = host == domain or host.endswith('.' + domain) if domain else False
                    pages.append(
                        {
                            'title': item.get('title', ''),
                            'url': url,
                            'date': item.get('date'),
                            'kind': 'official' if official else 'community',
                            'text': str(
                                item.get('content')
                                or item.get('summary')
                                or item.get('snippet')
                                or ''
                            )[:4500],
                        }
                    )
            except (httpx.HTTPError, ValueError):
                errors.append('搜索连接失败，请稍后重试。')
    result = {'pages': pages[:12], 'errors': errors, 'searched_queries': queries}
    if not pages:
        result['error'] = '；'.join(errors) or '公开检索暂未找到相关结果。'
    return result
