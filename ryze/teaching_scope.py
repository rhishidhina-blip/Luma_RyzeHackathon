"""Source-derived instructional sections, independent of school subject or vocabulary."""
import re
from collections import Counter

_HEADING = re.compile(r'(?m)^[ \t]*(?:#{1,6}[ \t]+(?P<markdown>[^\r\n]+)|(?P<caps>[A-Z][A-Z0-9 &:/()—–-]{2,90}))[ \t]*\r?$')
_NON_TEACHING = re.compile(r'^(?:practice(?: questions)?|answer(?: key|s)?|quiz|exercises?|assessment(?: questions)?|references)\b', re.I)


def instructional_sections(text):
    headings = list(_HEADING.finditer(text))
    # Repeated short display headings are usually page furniture in extracted PDFs.
    titles = Counter((match['markdown'] or match['caps']).strip().casefold()
                     for match in headings)
    sections = []
    for index, match in enumerate(headings):
        title = (match['markdown'] or match['caps']).strip()
        if not match['markdown']:
            if titles[title.casefold()] >= 3 and len(title.split()) <= 4:
                continue
            # Standalone chemical formulae are diagram labels, not an outline.
            if re.fullmatch(r'(?:[A-Z][a-z]?[0-9₀-₉]*)+', title) and any(c.isdigit() for c in title):
                continue
        start = match.end()
        end = headings[index + 1].start() if index + 1 < len(headings) else len(text)
        body = text[start:end].strip()
        # Acronyms can be real headings (e.g. ATP), but label-only diagram
        # fragments do not establish an instructional section.
        if (not match['markdown'] and re.fullmatch(r'[A-Z]{2,5}', title)
                and not re.search(r'[.!?](?:\s|$)', body)):
            continue
        if _NON_TEACHING.match(title) or len(text[start:end].split()) < 3:
            continue
        sections.append({'title': title, 'start': start, 'end': end})
    # Avoid imposing an outline on a plain source with only a document title.
    return tuple(sections) if len(sections) > 1 else ()


def missing_sections(sections, spans):
    spans = tuple(spans)
    return [section['title'] for section in sections if not any(
        span.end > section['start'] and span.start < section['end'] and len(span.quote.split()) >= 3
        for span in spans)]
