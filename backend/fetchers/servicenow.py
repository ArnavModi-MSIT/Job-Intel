"""ServiceNow's official public job feed (careers.servicenow.com), with full descriptions.

ServiceNow left SmartRecruiters in December 2026. One XML request returns every job.
"""
import re
import time
import xml.etree.ElementTree as ET

import requests

from .http_client import get_text
from .result import CollectionResult
from .standard import strip_html

FEED = "https://careers.servicenow.com/jobs/xml/?rss=true"


def parse_feed(xml):
    """Return (India jobs, number of jobs in the feed, problems)."""
    # The declaration can name an encoding, which ElementTree rejects in a str.
    root = ET.fromstring(re.sub(r"^\s*<\?xml[^>]*\?>", "", xml.lstrip("\ufeff")))
    rows = root.findall("job")
    if root.tag != "source" or not rows:
        raise ValueError("job feed schema unavailable")
    jobs, errors, seen = [], [], set()
    for row in rows:
        def text(name):
            return (row.findtext(name) or "").strip()
        if text("country").casefold() != "india":
            continue
        sid, title, url = text("referencenumber"), text("title"), text("url")
        if not sid or not title or not url.startswith("https://careers.servicenow.com/jobs/"):
            errors.append("listing missing ID, title or link")
            continue
        if sid in seen:
            continue
        seen.add(sid)
        description = strip_html(text("description"), max_chars=None)
        if not description:
            errors.append("description unavailable: " + sid)
        location = ", ".join(part for part in (text("city"), text("state"), "India") if part)
        jobs.append({"company": "servicenow", "source_id": sid, "title": title,
                     "location": location, "url": url, "description": description})
    return jobs, len(rows), errors


def collect(deadline=None):
    if deadline is not None and time.monotonic() >= deadline:
        raise RuntimeError("ServiceNow: listing deadline reached")
    with requests.Session() as session:
        xml = get_text(session, FEED)
    if not xml:
        raise RuntimeError("ServiceNow: job feed unavailable")
    try:
        jobs, total, errors = parse_feed(xml)
    except (ET.ParseError, ValueError) as exc:
        raise RuntimeError(f"ServiceNow: {exc}") from exc
    result = CollectionResult(jobs, status="partial" if errors else "ok", error="; ".join(errors[:5]))
    result.source_counts = dict(reported=total, unique=len(jobs))
    return result
