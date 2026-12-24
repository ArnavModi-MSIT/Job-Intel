"""Best-effort application closing date, from a source field or the posting text.

Only an explicit label ("Closing date", "Apply by", "Last date to apply",
"Applications close on", "Deadline") followed by a date is read, so ordinary
dates in a description (posting date, event dates) are never mistaken for a
deadline. Returns an ISO ``YYYY-MM-DD`` string or None.
"""
from datetime import date, datetime
import re

_LABEL = (r"(?:job\s+posting\s+end\s+date|posting\s+end\s+date|closing\s+date|close\s+date|date\s+of\s+closing|apply\s+(?:by|before|until)|"
          r"last\s+date(?:\s+(?:to|for|of)\s+(?:apply(?:ing)?|application|applications|submission))?|"
          r"applications?\s+(?:will\s+)?(?:close|closes|closing)(?:\s+(?:on|by))?|"
          r"application\s+deadline|deadline(?:\s+to\s+apply)?|expires?\s+on|valid\s+(?:until|till|through))")
_MONTHS = "jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec"
_DATE_PATTERNS = [
    # 30 Jan 2027, 30th January, 2027
    (re.compile(rf"(\d{{1,2}})(?:st|nd|rd|th)?[\s\-/]+({_MONTHS})[a-z]*\.?,?[\s\-/]+(\d{{4}})", re.I), "dmy_name"),
    # January 30, 2027
    (re.compile(rf"({_MONTHS})[a-z]*\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})", re.I), "mdy_name"),
    # 2027-01-30
    (re.compile(r"(\d{4})-(\d{2})-(\d{2})"), "iso"),
    # 30/01/2027 or 30-01-2027 (day first, the Indian convention)
    (re.compile(r"(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{4})"), "dmy_num"),
]
_LABEL_RE = re.compile(_LABEL + r"\s*(?:is|are|:|-|–|—|=)?\s*(?:on\s+)?", re.I)


_MONTH_NUMBERS = {name: n for n, name in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}


def _month(name):
    return _MONTH_NUMBERS.get(name.lower()[:3])


def _build(kind, g):
    try:
        if kind == "dmy_name":
            return date(int(g[2]), _month(g[1]), int(g[0]))
        if kind == "mdy_name":
            return date(int(g[2]), _month(g[0]), int(g[1]))
        if kind == "iso":
            return date(int(g[0]), int(g[1]), int(g[2]))
        return date(int(g[2]), int(g[1]), int(g[0]))
    except (ValueError, TypeError):
        return None


def parse_date(value):
    """ISO date string for a source-supplied value (ISO timestamp or common date text)."""
    if not value:
        return None
    text = str(value).strip()
    for kind_re, kind in _DATE_PATTERNS:
        m = kind_re.search(text)
        if m:
            found = _build(kind, m.groups())
            if found:
                return found.isoformat()
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        return None


def extract_closing_date(text):
    if not text:
        return None
    for label in _LABEL_RE.finditer(text):
        window = text[label.end():label.end() + 40]
        best = None
        for kind_re, kind in _DATE_PATTERNS:
            m = kind_re.match(window.lstrip())
            if m:
                best = _build(kind, m.groups())
                if best:
                    return best.isoformat()
    return None


def is_expired(closing_date, today=None):
    if not closing_date:
        return False
    try:
        return date.fromisoformat(closing_date) < (today or date.today())
    except ValueError:
        return False
