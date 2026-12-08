"""Conservative, review-only definition candidates from selectable PDF text."""

import re

from .pdf_text import (
    CALLOUT, GLOSSARY_MEANING_HEADERS, GLOSSARY_TERM_HEADERS, METADATA, ORDINAL,
    VERBAL_GLOSS, aligned_cells, bullet_text, exercise_context,
    is_non_instructional_page, segments, short_heading, spaced_tables, taught_heading, without_tables,
)


LABEL = re.compile(r"^definition(?:\s+\d+(?:\.\d+)*)?\s*[:.\-]?\s*(.*)$", re.I)
COLON = re.compile(r"^(?P<term>.{2,85}?)\s*:\s*(?P<body>.{15,})$")
DASH = re.compile(r"^(?P<term>.{2,85}?)\s+[\u2013\u2014-]\s+(?P<body>.{15,})$")
SENTENCE = re.compile(
    r"^(?P<term>[A-Z][\w'()/-]*(?:\s+[\w'()/-]+){0,5}?)\s+"
    r"(?P<link>is|are|means|refers\s+to|describes|measures|estimates?|incorporates?|allows)\s+(?P<body>.+)$"
)
SECTION = re.compile(r"^(definitions|glossary|key terms|key vocabulary)\s*:?$", re.I)
OTHER_SECTION = re.compile(
    r"^(chapter\b|exercises?\b|review questions?\b|references\b|bibliography\b)",
    re.I,
)
EXCLUDED_TERMS = re.compile(
    r"^(?:example|exercise|chapter|figure|table|page|summary|note|tip|"
    r"question|answer|learning outcome|the|this|these|those|it|we|they|when|a|an|"
    r"(?:goal|scenario|case|option|recommendation)\s+\d+|"
    r"presenter|date|scope|source coverage|instructor|what matters|implication|step|exam (?:tip|point)|"
    r"tl;?dr|interpretation|exam trap|first pass|second pass|third pass|final pass|"
    r"return not)\b",
    re.I,
)
DEFINITION_PREDICATE = re.compile(
    r"^(?:the (?:process|movement|change|speed|amount|rate|time|value|measure|tendency|"
    r"difference|ratio|total|sum|weighted|method|practice|ability|fraction|price|"
    r"degree|return|result|distance|attractive|portion|risk|spread|period|deliberate sale)|a|an|"
    r"(?:the )?investor.s long.term target|(?:government|publicly).owned|"
    r"(?:(?:economic|statistical) )?forecasts?|expectations|estimates|"
    r"the most commonly (?:quoted|used)|defined as|calculated as|used to measure)\b", re.I,
)
GLOSS = re.compile(r"^(?:a |an |the |relying |preferring |seeking |overestimating |"
                   r"being |overweighting |compensation |consistency )", re.I)
TOPIC_LABEL = re.compile(r"^(?:characteristics|strengths|weaknesses|examples|uses|"
                         r"tracks|formula|summary|objectives|challenges|benefits|"
                         r"advantages|limitations|market implications|risks|formula|the discount rate|"
                         r"result|example|solution|short-term|long-term|summary table)$", re.I)
INLINE_CONTEXT = re.compile(r"^(?:what (?:is|are)|how does|why is)\b", re.I)
PARENTHETICAL_GLOSS = re.compile(r"^([^()]{3,80})\s+\(([^()]{10,})\)\s*[.]?$")
LIST_DEFINITION = re.compile(
    r"^(.{3,80}?)\s+(includes?|consists? of|is made up of|helps? evaluate)\s*:$",
    re.I,
)
NAMING = re.compile(r"^(?:this|that)(?: is| are) (?:known|called|referred to)(?: as)? (.+?)[.]?$", re.I)
GLOSS_CLAUSE = re.compile(
    r"^(?:compensation|the ability|the risk|the likelihood|"
    r"a[n]? (?:currency|measure|method|process|value|rate|ratio))\b", re.I,
)
MAX_TABLE_ROWS = 40


def _clean(line):
    line = line.strip().replace("\u00ad", "").replace("\ufb01", "fi").replace("\ufb02", "fl")
    line = re.sub(r"^[\u2022\u25cf*]\s*", "", line)
    return re.sub(r"\s+", " ", line).strip()


def _header_key(value):
    """Normalise a short table heading without changing its visible content."""
    return re.sub(r"[^a-z]+", " ", _clean(value).casefold()).strip()


def _column_segments(raw):
    """Return visible columns from pypdf's layout-preserving text output."""
    if "|" in raw:
        pieces = []
        position = 0
        for piece in raw.split("|"):
            cleaned = _clean(piece)
            if cleaned:
                leading_space = len(piece) - len(piece.lstrip())
                pieces.append((position + leading_space, cleaned))
            position += len(piece) + 1
        return pieces
    return segments(raw)


def _definition_table_header(raw):
    segments = _column_segments(raw)
    if not 2 <= len(segments) <= 6:
        return None
    headers = [_header_key(value) for _, value in segments]
    if (
        headers[0] not in GLOSSARY_TERM_HEADERS
        or headers[1] not in GLOSSARY_MEANING_HEADERS
    ):
        return None
    return segments


def _table_definition_candidates(lines, page_number):
    """Read explicit Term/Meaning tables without guessing at ordinary prose."""
    found = []
    for header_index, raw in enumerate(lines):
        header = _definition_table_header(raw)
        if not header:
            continue

        starts = [position for position, _ in header[1:]]
        delimiter = "\t" if "\t" in raw else "|" if "|" in raw else ""
        current = None
        rows = []
        for row_raw in lines[header_index + 1:]:
            line = _clean(row_raw)
            if not line:
                continue
            if SECTION.match(line) or OTHER_SECTION.match(line):
                break

            cells = (
                row_raw.strip("|").split(delimiter) if delimiter
                else aligned_cells(row_raw, starts)
            )
            term, meaning = (_clean(cell) for cell in cells[:2]) if len(cells) >= 2 else ("", "")
            if term and meaning and _valid_term(term):
                if current:
                    rows.append(current)
                current = {"term": term, "definition": meaning}
                if len(rows) >= MAX_TABLE_ROWS:
                    break
                continue
            if current and not term and meaning:
                combined = f"{current['definition']} {meaning}"
                if len(combined) <= 1200:
                    current["definition"] = combined
                    continue
            break

        if current and len(rows) < MAX_TABLE_ROWS:
            rows.append(current)
        valid_rows = [
            row for row in rows
            if _valid_term(row["term"]) and _valid_definition(row["definition"])
        ]
        # Two valid rows make it clear this is a genuine glossary-style table,
        # rather than a one-off two-column layout elsewhere in the document.
        if len(valid_rows) >= 2:
            found.extend({
                "term": row["term"],
                "definition": row["definition"],
                "page": page_number,
                "confidence": "strong",
            } for row in valid_rows)
    return found


def _valid_term(term):
    term = term.strip(" .:-\u2013\u2014")
    return bool(
        2 <= len(term) <= 85
        and len(term.split()) <= 8
        and any(char.isalpha() for char in term)
        and not EXCLUDED_TERMS.match(term)
        and not TOPIC_LABEL.fullmatch(term)
        and not CALLOUT.fullmatch(term)
        and not re.fullmatch(r'[A-Z]{2,8}\s*\d{2,8}', term)
        and not re.search(r"[.!?]", term)
        and not re.search(r"[=<>±×÷^_]", term)
    )


NUMERIC_VALUE = re.compile(r"^[\s(\[−–+\-]*[$€£]?\d+(?:[.,]\d+)?\s*(?:%|bps?\b|basis points?\b|[x×])", re.I)
HEADING_EXPLANATION = re.compile(
    r"^(?:compensation for|most commonly quoted|expected returns? (?:driven|determined|constructed)|"
    r"extends\b|change in |(?:models?|estimates?|measures?|uses?|captures?|aims? to)\b|"
    r"(?:the |an? )?(?:process|method|measure|amount|rate|ratio|risk|tendency) (?:of|for|that|used))",
    re.I,
)
TERM_SUFFIX = re.compile(
    r"\b(?:models?|methods?|approach|estimation|estimators?|clustering|smoothing|premium|risks?|"
    r"spreads?|theory|rate|yield|flows?|matrix|trade|persistence|sustainability|overshooting|"
    r"mean|growth|returns?|funds?|horizons?|constraints?|allocation|rebalancing)\b", re.I,
)
COMPOSITION = re.compile(r"^(?:combines|consists of|is made up of|linked to|driven by):$", re.I)


def _term_heading(line):
    label = taught_heading(line)
    return label if label and TERM_SUFFIX.search(label) and _valid_term(label) else ""


def _data_row(raw):
    return len(segments(raw)) >= 2 and (
        len(re.findall(r"\d+(?:[.,]\d+)?\s*(?:%|bps?\b|[×])", raw, re.I)) >= 2
        or bool(re.search(r"\s{8,}\S.*:\s*\d", raw))
    )


def _parallel_row(lines, index):
    """Distinguish repeated column alignment from a justified prose line."""
    parts = segments(lines[index])
    if len(parts) != 2 or parts[1][0] - parts[0][0] - len(parts[0][1]) < 12:
        return False
    return any(
        len(neighbour) == 2 and all(
            abs(current[0] - other[0]) <= 2 for current, other in zip(parts, neighbour)
        )
        for nearby in lines[max(0, index - 2):index] + lines[index + 1:index + 3]
        if (neighbour := segments(nearby))
    )


def _supporting_bullets(lines, start):
    items = []
    for marked, value in lines[start:start + 8]:
        if not value:
            if items:
                break
            continue
        if not bullet_text(marked) or value.endswith(":") or NUMERIC_VALUE.match(value):
            break
        items.append(value.rstrip("."))
    return items


def _valid_definition(body):
    return (
        12 <= len(body) <= 1200
        and len(body.split()) >= 3
        and not re.search(r"[=→]", body)
        and not METADATA.match(body)
        and not NUMERIC_VALUE.match(body)
        and not body.rstrip().endswith(":")
    )


def _split_entry(line):
    for pattern in (COLON, DASH):
        match = pattern.match(line)
        if match and _valid_term(match.group("term")):
            return match.group("term"), match.group("body"), pattern is COLON
    return None


def _extend_body(body, lines, start):
    """Join a few visual lines only when a definition has not ended yet."""
    consumed = 0
    while consumed < 3 and start + consumed < len(lines):
        line = lines[start + consumed]
        if not line or body.rstrip().endswith((".", "!", "?")):
            break
        if (
            LABEL.match(line) or SECTION.match(line) or _split_entry(line)
            or CALLOUT.fullmatch(line) or ORDINAL.fullmatch(line)
            or bullet_text(line) or METADATA.match(line)
            or (line[0].isupper() and short_heading(line))
        ):
            break
        if len(body) + len(line) > 1200:
            break
        body += " " + line
        consumed += 1
    return body, consumed


INLINE_TERM = re.compile(r"(?<=[.!?])\s+(?=[A-Z][\w()'-]*(?:[ -][\w()'-]+){0,5}:\s)")


def _split_inline_entries(raw):
    """Expose separate terms from short glossary-style paragraphs."""
    if len(segments(raw)) != 1 or "=" in raw or bullet_text(raw.strip()):
        return [raw]
    lead = _clean(raw)
    if _split_entry(lead) and INLINE_TERM.search(lead):
        return INLINE_TERM.split(lead)
    return [raw]


def find_definition_candidates(page_text, page_number):
    """Return candidates, never authoritative definitions or database writes."""
    raw_lines = (page_text or "").splitlines()
    if is_non_instructional_page(raw_lines):
        return []
    candidates = _table_definition_candidates(raw_lines, page_number)
    tables = list(spaced_tables(raw_lines))
    raw_lines = without_tables(raw_lines, tables)
    # Keep line structure while joining wrapped glossary paragraphs containing
    # two or more distinct labelled entries.
    expanded = []
    for raw in raw_lines:
        expanded.extend(_split_inline_entries(raw))
    raw_lines = expanded
    question, solution = exercise_context(raw_lines)
    if question and not solution:
        return candidates
    seen = {candidate["term"].casefold() for candidate in candidates}
    lines = [(" ".join(raw.split()), _clean(raw)) for raw in raw_lines]
    in_glossary = False
    previous = ""
    last_heading = ("", 0)
    group_entries = []

    def add(term, body, confidence="possible"):
        if _valid_term(term) and _valid_definition(body) and term.casefold() not in seen:
            seen.add(term.casefold())
            candidates.append({
                "term": term, "definition": body, "page": page_number, "confidence": confidence,
            })

    for table in tables:
        if table.kind == "axis":
            for _, *fields in table.rows:
                for field in fields:
                    if ":" in field:
                        term, meaning = field.split(":", 1)
                        add(term.strip(), meaning.strip(), "strong")

    index = 0
    while index < len(lines):
        marked, line = lines[index]
        index += 1
        if not line:
            continue
        if _data_row(raw_lines[index - 1]) or NUMERIC_VALUE.match(line):
            previous = ""
            continue
        if _parallel_row(raw_lines, index - 1):
            previous = ""
            continue
        context, previous = previous, line
        if not bullet_text(marked) and (heading := _term_heading(line)):
            last_heading = heading, index
        if not bullet_text(marked) and not NAMING.fullmatch(line):
            group_entries.clear()
        elif bullet_text(marked):
            group_entries.append(line.rstrip("."))
        naming = NAMING.fullmatch(line)
        if naming and 2 <= len(group_entries) <= 8:
            # Use the visible lead-in, including constraints such as "cannot".
            for raw, lead in reversed(lines[:index - 1]):
                if lead and not bullet_text(raw):
                    if lead.endswith(":"):
                        definition = f"{lead[:-1]} {', '.join(group_entries)}."
                        add(re.sub(r"^the\s+", "", naming.group(1), flags=re.I), definition)
                    break
            continue
        if SECTION.fullmatch(line):
            in_glossary = True
            continue
        if OTHER_SECTION.match(line):
            in_glossary = False
            continue
        if CALLOUT.fullmatch(line) or METADATA.match(line) or ORDINAL.fullmatch(line):
            continue

        if glossary := VERBAL_GLOSS.fullmatch(line):
            add(glossary["term"], glossary["body"])
            continue

        labelled = LABEL.match(line)
        if labelled:
            line = labelled.group(1).strip() or next(
                (value for _, value in lines[index:] if value), ""
            )
            if not labelled.group(1).strip():
                while index < len(lines) and lines[index][1] != line:
                    index += 1
                index += 1

        remaining = [raw for raw, _ in lines[index:index + 4]]
        entry = _split_entry(line)
        if entry:
            term, body, colon = entry
            body, consumed = _extend_body(body, remaining, 0)
            parts = INLINE_TERM.split(body)
            if len(parts) > 1:
                body = parts[0]
                for part in parts[1:]:
                    if inline := _split_entry(part):
                        add(inline[0], inline[1], "strong")
            if _valid_definition(body):
                add(term, body, "strong" if labelled or colon else "possible")
                index += consumed
            continue

        following = next((i for i in range(index, len(lines)) if lines[i][1]), None)
        if (labelled or in_glossary) and _valid_term(line) and following is not None:
            tail = [raw for raw, _ in lines[following + 1:following + 4]]
            body, consumed = _extend_body(lines[following][1], tail, 0)
            if _valid_definition(body) and not _split_entry(lines[following][1]):
                add(line, body, "strong" if labelled else "possible")
                index = following + 1 + consumed
                continue

        gloss = PARENTHETICAL_GLOSS.fullmatch(line) if bullet_text(marked) else None
        if gloss and GLOSS.match(gloss.group(2)) and not re.match(r"^(?:an?|the)$", gloss.group(1), re.I):
            if not re.match(r"^(?:alternative|example)$", gloss.group(1), re.I):
                add(gloss.group(1).strip(), gloss.group(2))
            continue

        composition = LIST_DEFINITION.fullmatch(line)
        tracks = re.fullmatch(r"tracks\s*:", line, re.I) and short_heading(context)
        if composition or tracks:
            term, relation = composition.groups() if composition else (context, "tracks")
            term = re.sub(r"^the\s+", "", term, flags=re.I)
            entries = []
            for raw, value in lines[index:index + 10]:
                if not value:
                    continue
                if not bullet_text(raw) or value[-1] == ":":
                    break
                if entries and short_heading(value) and not value.endswith("."):
                    break
                entries.append(value.rstrip("."))
            if len(entries) >= 2:
                add(term, f"{term} {relation} {'; '.join(entries)}.")
            continue

        header = _term_heading(context)
        if header and COMPOSITION.fullmatch(line):
            items = _supporting_bullets(lines, index)
            if len(items) >= 2:
                relation = {"linked to:": "is linked to", "driven by:": "is driven by"}.get(line.casefold(), "combines")
                add(header, f"{header} {relation} {'; '.join(items)}.")
                continue

        nearby_heading, heading_position = last_heading
        if not header and index - heading_position <= 7 and re.match(r"^expected returns? (?:driven|determined|constructed)", line, re.I):
            header = nearby_heading
        if header and not bullet_text(marked) and "=" not in line:
            question_parts = re.fullmatch(r"(Is|Can) ((?:the |an? )?\w+) (.+)\?", line, re.I)
            if question_parts:
                verb, subject, detail = question_parts.groups()
                if subject.casefold() == "it":
                    earlier = next(
                        (match[1] for _, raw in reversed(lines[max(0, index - 6):index - 1])
                         if (match := re.match(r"^Is ((?:the |an? )\w+) ", raw, re.I))),
                        subject,
                    )
                    subject = earlier
                add(header, f"Whether {subject} {verb.lower()} {detail}.")
                continue
            if re.match(r"^the .+ is (?:often|commonly) used to ", line, re.I):
                if header.casefold() in line.casefold():
                    add(header, line)
                    continue
            continuation = _extend_body(line, remaining, 0)
            if HEADING_EXPLANATION.match(line):
                add(header, continuation[0])
                index += continuation[1]
                continue
            if re.match(r"^(?:high|low)\s+volatility\s+follows\b", line, re.I):
                paired = lines[index][1] if index < len(lines) else ""
                if re.match(r"^(?:high|low)\s+volatility\s+follows\b", paired, re.I):
                    add(header, f"{line} {paired}")
                    continue

        if nearby_heading and 0 < index - heading_position <= 3 and "=" not in line:
            if (
                re.match(r"^(?:currencies|prices|markets)\s+may\s+move\s+excessively", line, re.I)
                and re.search(r"\bovershooting\b", nearby_heading, re.I)
            ):
                add(nearby_heading, _extend_body(line, remaining, 0)[0])
                continue
            if re.match(r"^each\s+.+\s+represents\b", line, re.I) and nearby_heading.casefold().endswith("theory"):
                explanation = next((value for _, value in lines[index:index + 4] if value), "")
                if re.match(r"^.+\s+adjust so\b", explanation, re.I):
                    add(nearby_heading, f"{line} {explanation}")
                    continue

        # A question heading such as "What is a …?" names the term even if
        # the explanatory sentence starts with a definite article.
        question_term = re.fullmatch(r"What (?:is|are) (?:an? |the )?(.+)\?", context, re.I)
        if question_term and re.search(r"\b(?:is|are|means)\b", line, re.I) and "=" not in line:
            body = re.split(r"(?<=[.!?])\s+(?=[A-Z])", line, maxsplit=1)[0]
            add(question_term.group(1), body)
            continue

        sentence_text = re.sub(r"^(?:The|A|An)\s+(?=\w)", "", line)
        if sentence_text != line:
            sentence_text = sentence_text[:1].upper() + sentence_text[1:]
        sentence = SENTENCE.match(sentence_text)
        if sentence and (
            sentence.group("link") not in {"is", "are"}
            or DEFINITION_PREDICATE.match(sentence.group("body"))
        ):
            if sentence.group("link") in {"estimate", "estimates", "incorporate", "incorporates"} and bullet_text(marked):
                continue
            if CALLOUT.fullmatch(context) or sentence.group("body").endswith(":") and not (
                INLINE_CONTEXT.match(context) or "forecast" in sentence.group("body").casefold()
            ):
                continue
            body, consumed = _extend_body(line, remaining, 0)
            if sentence.group("body").endswith(":"):
                entries, qualifier = [], ""
                for offset in range(index, min(index + 8, len(lines))):
                    item = bullet_text(lines[offset][0])
                    if not lines[offset][1]:
                        continue
                    if not item:
                        column = segments(raw_lines[offset])[-1][1]
                        if entries and column.startswith("of ") and column.endswith(" such as:"):
                            qualifier = " " + column.removesuffix(" such as:")
                        break
                    entries.append(item.rstrip("."))
                if entries:
                    lead = re.sub(r"\bthe:$", "", line, flags=re.I).rstrip(": ")
                    body = lead + " " + ", ".join(entries) + qualifier + "."
            term = re.sub(r"\s+(?:explicitly|typically|generally|often)$", "", sentence.group("term"), flags=re.I)
            acronym = re.search(r"\(([A-Z]{2,8})\)$", context)
            if acronym and acronym[1].casefold() == term.casefold():
                term = context
            add(term, body)
            index += consumed
            continue

        if (
            short_heading(context) and not CALLOUT.fullmatch(context)
            and not _split_entry(context) and GLOSS.match(line)
            and (GLOSS_CLAUSE.match(line) or bullet_text(marked))
        ):
            body, consumed = _extend_body(line, remaining, 0)
            add(context.removesuffix(":"), body)
            index += consumed

    return candidates
