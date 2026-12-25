"""IBM public search: India catalogue and full indexed posting bodies."""
import re
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs, urlsplit

import requests
from .http_client import get_text, post_json
from .result import CollectionResult
from .standard import strip_html

ENDPOINT = 'https://www-api.ibm.com/search/api/v2'
SEARCH_URL = 'https://www.ibm.com/in-en/careers/search?field_keyword_05%5B0%5D=India'
PAGE_SIZE, MAX_PAGES = 100, 200
DETAIL_URL = 'https://careers.ibm.com/en_US/careers/JobDetailWidget?jobId={}'
DETAIL_WORKERS = 6
# careers.ibm.com can answer with an AWS WAF challenge: HTTP 202 and an empty
# body. That is a refusal, not a posting without the field, so stop asking.
MAX_DETAIL_REFUSALS = 3
# The search index body omits the "Years of Experience" field; the detail
# widget renders it as <strong>Years of Experience:</strong><br>5&nbsp;-&nbsp;7.
_EXPERIENCE_RE = re.compile(
    r'Years\s+of\s+Experience\s*:\s*(?:</strong>)?\s*(?:<br\s*/?>)?\s*'
    r'(\d+(?:\.\d+)?(?:\s*\+)?(?:\s*(?:-|to)\s*\d+(?:\.\d+)?(?:\s*\+)?)?)', re.I)
FIELDS = ['title', 'url', 'body', 'field_keyword_05', 'field_keyword_08',
          'field_keyword_17', 'field_keyword_18', 'field_keyword_19']


def _values(value):
    return value if isinstance(value, list) else [value] if value else []


def _page(data):
    hits = data.get('hits') if isinstance(data, dict) else None
    if not isinstance(hits, dict) or not isinstance(hits.get('hits'), list):
        raise ValueError('IBM search response has no hits list')
    total = hits.get('total')
    relation = total.get('relation', 'eq') if isinstance(total, dict) else 'eq'
    count = total.get('value') if isinstance(total, dict) else total
    if isinstance(count, bool) or not isinstance(count, int) or count < 0:
        raise ValueError('IBM search response has no valid total')
    return hits['hits'], count, relation


def _record(hit):
    source = hit.get('_source') if isinstance(hit, dict) else None
    if not isinstance(source, dict):
        raise ValueError('posting has no source fields')
    if 'india' not in [str(v).strip().lower() for v in _values(source.get('field_keyword_05'))]:
        raise ValueError('posting lacks explicit India country')
    parts = urlsplit(source.get('url') or '')
    ids = parse_qs(parts.query).get('jobId') or []
    if (parts.scheme != 'https' or parts.hostname != 'careers.ibm.com' or parts.username
            or parts.password or parts.port not in (None, 443)
            or not parts.path.rstrip('/').endswith('/JobDetail')
            or len(ids) != 1 or not re.fullmatch(r'\d+', ids[0])):
        raise ValueError('posting has no valid IBM job identity')
    title = source.get('title')
    if not isinstance(title, str) or not title.strip():
        raise ValueError('posting title missing')
    locations = [str(v).strip() for v in _values(source.get('field_keyword_19')) if str(v).strip()]
    location = '; '.join(locations) or 'India'
    if not re.search(r'\bIndia\b', location, re.I):
        location += ', India'
    # description is a search snippet, never a full-text fallback.
    body = source.get('body')
    text = strip_html(body, max_chars=None) if isinstance(body, str) else ''
    return dict(company='ibm', source_id=ids[0], title=title.strip(), location=location,
                url=f'https://careers.ibm.com/careers/JobDetail?jobId={ids[0]}', description=text)


class DetailRefused(RuntimeError):
    """The detail page was not served (bot check, empty page or rejected request)."""


def _detail_experience(session, job_id):
    """Years-of-experience text from the posting's detail widget, or ''."""
    html = get_text(session, DETAIL_URL.format(job_id))
    if not (html or '').strip() or (re.search(r'awsWaf|challenge-container|gokuProps', html)
                                    and not re.search(r'responsibilit|qualification|expertise', html, re.I)):
        raise DetailRefused('bot check or empty page')
    match = _EXPERIENCE_RE.search(html.replace('&nbsp;', ' ').replace('\xa0', ' '))
    return re.sub(r'\s+', ' ', match.group(1)).strip() if match else ''


def _add_experience(session, jobs, deadline, errors):
    refusals = []

    def one(job):
        if len(refusals) >= MAX_DETAIL_REFUSALS:
            return job, None, None
        if deadline is not None and time.monotonic() >= deadline:
            return job, None, 'deadline reached'
        try:
            return job, _detail_experience(session, job['source_id']), None
        except DetailRefused:
            refusals.append(job['source_id'])
            return job, None, None
        except Exception as exc:  # one bad detail page must not drop the catalogue
            return job, None, f"experience fetch failed for {job['source_id']}: {exc}"
    todo = [j for j in jobs if not re.search(r'years\s+of\s+experience', j['description'], re.I)]

    def results():
        # Ask one at a time first: when the site refuses, thousands of further
        # requests would only be refused too.
        for job in todo[:MAX_DETAIL_REFUSALS]:
            yield one(job)
        with ThreadPoolExecutor(max_workers=DETAIL_WORKERS) as pool:
            yield from pool.map(one, todo[MAX_DETAIL_REFUSALS:])

    if todo:
        for job, years, error in results():
            if error:
                errors.append(error)
            elif years:
                job['description'] = f"{job['description']}\nYears of Experience: {years}".strip()
    if len(refusals) >= MAX_DETAIL_REFUSALS:
        errors.insert(0, 'years of experience unavailable: IBM job pages returned a bot check or empty page; stopped asking')
    elif refusals:
        errors.append(f'years of experience unavailable for {len(refusals)} posting(s)')


def collect(deadline=None):
    jobs, errors, seen = [], [], set()
    total, offset = None, 0
    with requests.Session() as session:
        session.headers.update({'Accept': 'application/json', 'Referer': SEARCH_URL})
        for _ in range(MAX_PAGES):
            if deadline is not None and time.monotonic() >= deadline:
                errors.append('deadline reached')
                break
            payload = {'appId': 'careers', 'scopes': ['careers2'], 'size': PAGE_SIZE,
                       'from': offset, '_source': FIELDS,
                       # Default relevance ties drift between requests/replicas.
                       'sort': [{'_id': 'asc'}],
                       'query': {'bool': {'must': [{'term': {'field_keyword_05': 'India'}}]}}}
            data = post_json(session, ENDPOINT, json=payload)
            try:
                rows, count, relation = _page(data)
            except ValueError as exc:
                errors.append(str(exc))
                break
            if total is not None and count != total:
                errors.append(f'total changed from {total} to {count}')
            total = count
            if relation != 'eq':
                errors.append('search total is a lower bound')
            if data.get('timed_out') or (data.get('_shards') or {}).get('failed', 0):
                errors.append('search timed out or shards failed')
            fresh = 0
            for hit in rows:
                try:
                    job = _record(hit)
                except (ValueError, TypeError) as exc:
                    errors.append(str(exc))
                    continue
                if job['source_id'] in seen:
                    continue
                seen.add(job['source_id'])
                fresh += 1
                jobs.append(job)
                if not job['description']:
                    errors.append('full description unavailable: ' + job['source_id'])
            offset += len(rows)
            if relation == 'eq' and offset >= count:
                break
            if not rows or not fresh:
                errors.append('empty or repeated page before reported total')
                break
            time.sleep(0.2)
        else:
            errors.append('page limit reached')
        _add_experience(session, jobs, deadline, errors)
    if total is not None and len(seen) != total:
        errors.append(f'received {len(seen)} unique postings of {total}')
    if errors and not jobs:
        raise RuntimeError('IBM careers: ' + '; '.join(dict.fromkeys(errors))[:700])
    return CollectionResult(jobs, status='partial' if errors else 'ok',
                            error='; '.join(dict.fromkeys(errors))[:1200])
