"""Display-text cleanup applied before a posting is stored."""
import html
import re


def clean_title(title):
    """Decode HTML entities (including double-encoded "&amp;amp;") and collapse
    stray whitespace, so "Data Analytics &amp;amp; Platform  Lead " is stored as
    "Data Analytics & Platform Lead"."""
    text = title or ""
    for _ in range(3):
        decoded = html.unescape(text)
        if decoded == text:
            break
        text = decoded
    return re.sub(r"\s+", " ", text.replace("\xa0", " ")).strip()
