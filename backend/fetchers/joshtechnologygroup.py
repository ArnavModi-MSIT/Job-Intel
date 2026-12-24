"""Josh Technology Group's public WordPress career list and full job pages."""
import re
import time
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup
import requests

from backend.core.location import parse_country
from .http_client import get_text
from .result import CollectionResult
from .standard import strip_html

BASE = 'https://www.joshtechnologygroup.com'
SEARCH_URL = BASE + '/careers/'


def _url(value, listing=False):
    parts = urlsplit(urljoin(SEARCH_URL, value))
    pattern = r'/careers/(?:page/\d+/)?' if listing else r'/careers/[a-z0-9-]+/'
    path = parts.path.rstrip('/')+'/'
    if (parts.scheme != 'https' or parts.hostname not in {'joshtechnologygroup.com', 'www.joshtechnologygroup.com'}
            or parts.username or parts.password or parts.port not in (None, 443) or not re.fullmatch(pattern, path)):
        raise ValueError('Invalid Josh Technology Group career URL')
    return BASE+path


def _list(html):
    soup = BeautifulSoup(html, 'html.parser')
    # Current layout (Tailwind redesign): each opening is a.opening-row.
    anchors = soup.select('a.opening-row[href]')
    if not anchors:
        raise ValueError('JTG careers listing layout unavailable')
    jobs, errors = {}, []
    for anchor in anchors:
        try:
            url = _url(anchor['href'])
        except ValueError:
            errors.append('invalid opening URL')
            continue
        title_node = anchor.select_one('span')
        title = title_node.get_text(' ', strip=True) if title_node else re.sub(r'\s+Apply$', '', anchor.get_text(' ', strip=True))
        if url in jobs:
            continue
        if not title or title.strip().lower() in {'apply', 'apply now', 'view job'}:
            errors.append('opening title unavailable')
            continue
        jobs.setdefault(url, title)
    next_link = soup.select_one('.pagination a[rel="next"], a.next.page-numbers')
    next_url = _url(next_link['href'], listing=True) if next_link and next_link.get('href') else None
    return jobs, next_url, errors


def _detail(html, url):
    soup = BeautifulSoup(html, 'html.parser')
    canonical = soup.select_one('link[rel="canonical"][href]')
    if canonical and _url(canonical['href']) != url:
        raise ValueError('JTG detail canonical URL mismatch')
    main = soup.select_one('main')
    title = main.select_one('h1') if main else None
    sections = main.select('section[aria-label]') if main else []
    if not title or not title.get_text(' ', strip=True) or not sections:
        raise ValueError('JTG detail title/description layout unavailable')
    source_id = url.rstrip('/').rsplit('/', 1)[-1]
    texts, location = [], ''
    for dl in main.select('dl'):
        for dt in dl.select('dt'):
            label = dt.get_text(' ', strip=True).rstrip(': ').strip()
            dd = dt.find_next('dd') if dt.parent is None else (dt.parent.select_one('dd') or dt.find_next('dd'))
            value = dd.get_text(' ', strip=True).replace('\xa0', ' ') if dd else ''
            if not value:
                continue
            if re.fullmatch(r'(?:work\s+|job\s+)?locations?', label, re.I):
                location = value
            texts.append(f'{label}: {value}')
    for section in sections:
        for node in section.select('form, input, textarea, button, script, style, a.btn'):
            node.decompose()
        text = strip_html(str(section), max_chars=None)
        if text:
            texts.append(text)
    description = '\n\n'.join(texts)
    if not description:
        raise ValueError('JTG full description unavailable')
    if (parse_country(location) == 'Unknown' and re.search(r'\b(gurgaon|gurugram|noida|bengaluru|bangalore|hyderabad|chennai|pune|new delhi|mumbai)\b', location, re.I)):
        location += ', India'
    return dict(company='joshtechnologygroup', source_id=source_id, title=title.get_text(' ', strip=True),
                location=location or 'Unknown', url=url, description=description)


def collect(deadline=None):
    links, errors, pages = {}, [], set()
    url = SEARCH_URL
    with requests.Session() as session:
        for _ in range(100):
            if deadline is not None and time.monotonic() >= deadline:
                errors.append('listing deadline reached')
                break
            if url in pages:
                errors.append('repeated listing page')
                break
            pages.add(url)
            try:
                html = get_text(session, url)
                if html is None:
                    raise ValueError('JTG careers request failed')
                found, next_url, issues = _list(html)
                links.update(found)
                errors.extend(issues)
            except ValueError as exc:
                errors.append(str(exc))
                break
            if not next_url:
                break
            url = next_url
        else:
            errors.append('listing page limit reached')
        if errors and not links:
            raise RuntimeError('; '.join(errors))
        jobs, seen = [], set()
        for url, title in links.items():
            fallback = dict(company='joshtechnologygroup', source_id=url.rstrip('/').rsplit('/', 1)[-1],
                            title=title, location='Unknown', url=url, description='')
            if deadline is not None and time.monotonic() >= deadline:
                errors.append('detail deadline reached')
                job = fallback
            else:
                try:
                    html = get_text(session, url)
                    if html is None:
                        raise ValueError('detail request failed')
                    job = _detail(html, url)
                    if job['location'] == 'Unknown':
                        errors.append('location unavailable: '+title)
                    elif parse_country(job['location']) not in {'India', 'Unknown'}:
                        continue
                except ValueError as exc:
                    errors.append(title+': '+str(exc))
                    job = fallback
            if job['source_id'] not in seen:
                seen.add(job['source_id'])
                jobs.append(job)
    return CollectionResult(jobs, status='partial' if errors else 'ok', error='; '.join(dict.fromkeys(errors))[:1200])
