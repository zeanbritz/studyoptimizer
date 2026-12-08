"""Shared text and layout signals used by the PDF study detectors."""

import re
from bisect import bisect_right
from collections import namedtuple


BULLET = re.compile(r"^[\u2022\u25cf\u25aa\u25e6\u2023\u25a0\ufffd*]\s*(.+)$|^[-\u2013]\s+(.+)$")
ORDINAL = re.compile(r"^(?:(step)\s+)?(\d{1,2})(?:[.):]\s+|\s+)(.+)$", re.I)
SECTION = re.compile(r"^\d{1,2}(?:\s*\.\s*\d{1,2})*\s*\.\s+\.?\s*([A-Z].*?)\s*(?<![.!?])$")
QUESTION = re.compile(r"^questions?\s*(?:\d+|[a-z]\b)(?:\s*[:.\-]\s*(.+))?$", re.I)
METADATA = re.compile(
    r"^(?:presenter|lecturer|author|instructor|date|student name|module code|course code)\s*:",
    re.I,
)
CALLOUT = re.compile(
    r"^(?P<label>study note|key idea|key takeaway|important exam (?:point|tip)|exam (?:tip|point|trap|shortcut)|"
    r"important (?:data issue|relationship|insight|point)|central theme|key principle|conclusion|"
    r"n\.?b\.?|"
    r"investor.s decision|"
    r"important|implication|note|warning|remember|interpretation|TL;?DR|"
    r"the chapter in one sentence|core relationship|most to least accurate|best conclusion|"
    r"calculation discipline|decision rule|key judg(?:e)?ment)\b\s*(?:[.:]\s*(?P<body>.+)|[.:]?)$",
    re.I,
)
FURNITURE = re.compile(
    r"^(?:page\s+\d+|exam study guide|learning unit\s+\d+|activity\s+\d+|"
    r"(?:worked )?solutions?|thank you[!. ]*)$", re.I,
)


GLOSSARY_TERM_HEADERS = {
    "term", "terms", "key term", "key terms", "concept", "concepts",
    "word", "words", "vocabulary", "terminology", "bias", "biases", "phenomenon",
    "abbreviation", "acronym", "parameter",
}
GLOSSARY_MEANING_HEADERS = {
    "meaning", "meanings", "definition", "definitions", "description",
    "descriptions", "explanation", "explanations", "what it means",
}


def clean(line):
    return " ".join(line.replace("\u00ad", "").replace("\ufb01", "fi").replace("\ufb02", "fl").split())


def segments(raw):
    """Locate the text runs of an aligned row without losing their columns."""
    return [
        (match.start(), clean(match.group()))
        for match in re.finditer(r"\S+(?: \S+)*", raw)
    ]


def aligned_cells(raw, starts):
    """Place text runs in the visible columns with modest rounding tolerance."""
    cells = [""] * (len(starts) + 1)
    for position, value in segments(raw):
        index = bisect_right(starts, position + 2)
        cells[index] = " ".join(filter(None, (cells[index], value)))
    return cells


VERBAL_GLOSS = re.compile(
    r"^(?P<term>[A-Za-z][A-Za-z ]{3,60})\s*=\s*"
    r"(?P<body>(?:[\w-]+\s+){2,7}(?:capacity|ability|tendency))\.?$", re.I,
)


def bullet_text(line):
    match = BULLET.fullmatch(line)
    return (match.group(1) or match.group(2)) if match else ""


def is_non_instructional_page(lines):
    first = [clean(line) for line in lines if line.strip()][:12]
    if not first:
        return True
    if any(re.fullmatch(r"(?:table of )?contents", line, re.I) for line in first):
        return True
    return bool(
        len(first) <= 6 and any(METADATA.match(line) for line in first)
        and (
            sum(bool(METADATA.match(line)) for line in first) >= 2
            or re.match(r"^[A-Z]{2,8}\s*\d{2,8}\s*:", first[0])
        )
    )


def short_heading(line):
    """Identify short labels, while keeping full sentences out of headings."""
    return bool(
        line and len(line) <= 110 and len(line.split()) <= 13
        and line[0].isalpha() and not line.endswith((".", "?", "!", ";", ","))
        and not re.search(r"[=<>]", line)
        and not bullet_text(line)
    )


WORKED_SOLUTION = re.compile(r"\bsolutions?\b", re.I)
QUESTION_NUMBER = re.compile(r"^(?:questions?|exercise|problem)\s*(\d+)\b", re.I)
NUMBERED_HEADING = re.compile(r"^\d+(?:\s*\.\s*\d+)*[.)]?\s+([A-Z].+)$")


def exercise_context(lines):
    """Recognise question and answer headers without treating prose as a header."""
    number = None
    solution = False
    headers = [clean(line) for line in lines if line.strip()][:4]
    for line in headers:
        match = QUESTION_NUMBER.match(line)
        if match:
            number = int(match.group(1))
        if FURNITURE.fullmatch(line) or match:
            solution |= bool(WORKED_SOLUTION.search(line))
    return number, solution


def taught_heading(line):
    """Return a named subheading, including labelled subsections such as 6.1."""
    numbered = NUMBERED_HEADING.fullmatch(line)
    label = (numbered.group(1) if numbered else line).rstrip(":")
    if (
        not short_heading(label) or FURNITURE.fullmatch(label) or QUESTION.fullmatch(label)
        or not re.search(r"[A-Za-z]{3}", label)
    ):
        return ""
    return label


WORKED_INPUT = re.compile(r"^(?P<name>[^=:]{4,100}?)\s*(?:=|\s{5,})\s*(?P<value>[+-]?\d+(?:\.\d+)?\s*(?:%|bp))$", re.I)
END_OF_PERIOD = re.compile(r"\s+at (?:the )?end of (?:the )?(?:period|year)\b", re.I)


def worked_inputs(lines):
    """Match labelled percentage inputs only, from either tables or equations."""
    inputs = {}
    for raw in lines:
        match = WORKED_INPUT.fullmatch(raw.strip())
        if not match:
            continue
        label = clean(match["name"])
        if not label[0].isalpha() or "," in label:
            continue
        key = END_OF_PERIOD.sub("", label.casefold())
        value = "".join(match["value"].split()).lower()
        inputs[key] = (label, value)
    return inputs

SpacedTable = namedtuple("SpacedTable", "start end kind columns rows")


def spaced_tables(lines):
    """Read study tables whose visual rows are separated by blank lines."""
    for start, raw in enumerate(lines):
        header = segments(raw)
        if not 2 <= len(header) <= 6 or header[0][0] > 4:
            continue
        starts = [position for position, _ in header]
        columns = [text for _, text in header]
        first = columns[0].casefold()
        labels = " ".join(columns[1:]).casefold()
        if first == "question" and re.search(r"\b(answer|skill|marks?)\b", labels):
            kind = "quiz"
        elif re.fullmatch(r"classify by|basis of comparison|dimension", first) and len(columns) == 3:
            kind = "axis"
        elif re.fullmatch(r"feature|criterion|criteria|metric|characteristic", first) and len(columns) >= 3:
            kind = "features"
        elif len(columns) == 2 and re.match(r"^(?:benefits|advantages|reasons|pros)\b", first) and re.search(r"\b(?:costs|risks|drawbacks|limitations|cons)\b", labels):
            kind = "pros_cons"
        elif len(columns) == 2 and re.fullmatch(r"(?:contract|technical|key) terms?", first):
            kind = "terms"
        elif len(columns) >= 3 and (
            re.search(r"\b(?:trade-offs?|limitations?|advantages?|drawbacks?)\b", labels)
            or first == "listing"
        ):
            kind = "options"
        else:
            continue

        def cells(raw):
            parts = segments(raw)
            if not parts or any(min(abs(pos - origin) for origin in starts) > 2 for pos, _ in parts):
                return None
            return aligned_cells(raw, starts[1:])

        index = start + 1
        if index < len(lines) and lines[index].strip():
            tail = cells(lines[index])
            if not tail or sum(bool(value) for value in tail) != 1 or index + 1 >= len(lines) or lines[index + 1].strip():
                continue
            for col, value in enumerate(tail):
                if value:
                    columns[col] += " " + value
            index += 1
        if index >= len(lines) or lines[index].strip():
            continue
        rows, current = [], None
        end = start + 1
        for line_index in range(index + 1, min(len(lines), start + 85)):
            raw_line = lines[line_index]
            if not raw_line.strip():
                if current:
                    rows.append(current)
                    current = None
                continue
            row = cells(raw_line)
            if row is None or (current is None and not all(row)):
                break
            if current is None:
                current = row
            else:
                current = [" ".join(filter(None, (left, right))) for left, right in zip(current, row)]
            end = line_index + 1
        if current:
            rows.append(current)
        if len(rows) >= 2:
            yield SpacedTable(start, end, kind, columns, rows)


def without_tables(lines, tables):
    """Keep source line indices while excluding table text from prose heuristics."""
    result = list(lines)
    for table in tables:
        result[table.start:table.end] = [""] * (table.end - table.start)
    return result
