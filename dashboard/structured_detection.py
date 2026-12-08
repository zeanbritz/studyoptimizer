"""Conservative suggestions for the four structured learning-item types.

The scanner uses visible document signals - list markers, sequential numbering,
note labels and aligned table columns - rather than treating ordinary prose as
structured study material. Every result remains a draft for human review.
"""

import re
from decimal import Decimal
from itertools import combinations, groupby

from .pdf_text import (
    CALLOUT, FURNITURE, GLOSSARY_MEANING_HEADERS, GLOSSARY_TERM_HEADERS, ORDINAL,
    QUESTION, SECTION, aligned_cells as _comparison_cells, bullet_text,
    clean as _clean, exercise_context, is_non_instructional_page,
    segments as _segments, short_heading, spaced_tables, taught_heading, without_tables,
)


LIST_HEADING = re.compile(
    r"^(?:(?:assumptions?|key points?|main points?|requirements?|advantages?|"
    r"disadvantages?|causes?|limitations?|properties|criteria)\b.{0,75}|"
    r".{0,75}\b(?:effects?|checklists?|types|approaches)\b|.+\bmust)\s*:?$",
    re.I,
)
STEPS_HEADING = re.compile(
    r"^(?:worked (?:method|procedure|example)|(?:method|procedure|steps) (?:for|to|of|in)|how to)\b.{0,70}$",
    re.I,
)
COMPARISON_HEADING = re.compile(
    r"^(?:comparison of .+|.{3,75} compared|.{3,75} (?:versus|vs\.?) .{3,75})$",
    re.I,
)
ONLY_NUMBER = re.compile(r"^(\d{1,2})[.)]?$", re.I)
ACTION = re.compile(
    r"^(?:add|adjust|analy[sz]e|apply|assess|calculate|check|choose|collect|compare|compute|"
    r"confirm|create|decide|define|determine|divide|estimate|evaluate|find|formulate|gather|grow|start|"
    r"identify|interpret|list|measure|monitor|multiply|record|research|review|select|"
    r"specify|subtract|sum|test|use|verify|weigh|borrow|invest|conduct|commission|"
    r"perform|run|heat|cool|rinse|mix|wash|dry|prepare|remove|repeat|replace|store|wait|offset|identify)\b", re.I,
)
SUBHEADING = re.compile(
    r"^(?:strengths|weaknesses|characteristics|market implications|objectives|uses?|"
    r"examples?|risks|tracks|advantages|disadvantages|limitations|benefits|"
    r"best-performing assets|challenges|mainly|during (?:a |an |the )?\w+)$", re.I,
)
INTERPRETIVE = re.compile(
    r"^(?:therefore,|what matters is|these reduce|trend growth serves as|"
    r"most commonly used by|we can conclude that|this makes|analysts must|"
    r"\w+ reduce both|the \w+ value of .{3,90} is therefore|merely earning|"
    r".{3,90}\b(?:therefore tend to|form the foundation|is intended to be|"
    r"is typically linked to|is most useful for|depends on whether|result from|"
    r"directly is as difficult|exert strong|seeks the highest|until .{3,70} equalized)\b)", re.I,
)
TABLE_FIRST_COLUMNS = {
    "feature", "criterion", "criteria", "type", "component", "approach",
    "decision", "investment", "measure", "variable", "metric", "asset class", "stage",
}
STEP_TABLE_FIRST_COLUMNS = {
    "step", "steps", "step number", "step no", "number", "numbered step", "no",
}
MAX_ITEMS = 20


def _is_furniture(line):
    return bool(FURNITURE.fullmatch(_clean(line)))


def _is_boundary(line):
    line = _clean(line)
    return bool(
        _is_furniture(line) or SECTION.fullmatch(line) or QUESTION.fullmatch(line)
        or STEPS_HEADING.fullmatch(line) or COMPARISON_HEADING.fullmatch(line)
        or CALLOUT.fullmatch(line)
        or SUBHEADING.fullmatch(line.rstrip(":")) or line.endswith(":")
        or line.upper().startswith("CHAPTER ")
    )


def _is_question_page(lines):
    number, solution = exercise_context(lines)
    return bool(
        number and not solution
        and any(re.match(r"^(?:activity|exercise|problem)\s+\d+", _clean(raw), re.I)
                for raw in lines[:8])
    )


def _candidate(title, page, **fields):
    return {"title": title[:255], "page": page, "confidence": "possible", **fields}


def _entry(text):
    text = _clean(text)
    if ":" in text:
        label, detail = text.split(":", 1)
        if 1 < len(label) <= 120 and detail.strip():
            return {"text": label.strip()[:255], "description": detail.strip()[:500]}
    return {"text": text[:255], "description": text[255:755].strip()}


def _marker(raw):
    line = _clean(raw)
    bullet = bullet_text(line)
    if bullet:
        return None, bullet
    numbered = ORDINAL.fullmatch(line)
    if numbered:
        return int(numbered.group(2)), numbered.group(3)
    return None


def _collect_plain_list_entries(lines, start):
    """Fallback for clean PDFs that omit bullet glyphs during extraction."""
    entries, pending = [], []
    for raw in lines[start + 1:]:
        line = _clean(raw)
        if not line or _is_furniture(line):
            continue
        if _is_boundary(line) or _marker(raw):
            break
        pending.append(line)
        joined = " ".join(pending)
        if joined.endswith((".", "!", "?", ";")):
            entries.append(_entry(joined))
            pending = []
        if len(entries) >= MAX_ITEMS:
            break
    return entries


def _list_runs(lines):
    """Read contiguous, visually marked groups without absorbing the next heading."""
    index = 0
    while index < len(lines):
        start = index
        marker = _marker(lines[index])
        if not marker or len(_segments(lines[index])) >= 2 and _clean(lines[index]).count("\u2022") > 1:
            index += 1
            continue
        first_number = marker[0]
        indent = len(lines[index]) - len(lines[index].lstrip())
        entries = []
        while marker and marker[0] == (
            None if first_number is None else first_number + len(entries)
        ) and abs(len(lines[index]) - len(lines[index].lstrip()) - indent) <= 3:
            text = marker[1]
            if entries and short_heading(text) and index + 1 < len(lines):
                next_line = next(
                    (_clean(raw).rstrip(":") for raw in lines[index + 1:] if raw.strip()), ""
                )
                if text.istitle() and next_line.casefold() in {"example", "examples"}:
                    break
            index += 1
            while index < len(lines) and lines[index].strip() and not _marker(lines[index]):
                continuation = _clean(lines[index])
                if (
                    _is_boundary(continuation) or text.endswith((".", "!", "?", ";"))
                    or not continuation[0].islower()
                    or len(_segments(lines[index])) > 2
                ):
                    break
                text += " " + continuation
                index += 1
            entries.append(text)
            if index < len(lines) and not lines[index].strip():
                next_index = index
                while next_index < len(lines) and not lines[next_index].strip():
                    next_index += 1
                if next_index < len(lines) and _marker(lines[next_index]):
                    index = next_index
            marker = _marker(lines[index]) if index < len(lines) else None
        yield start, [entry for entry in entries if not entry.endswith(":")], first_number


def _list_context(lines, start):
    """Get the nearest visible group label, subtopic and section in reading order."""
    preceding = [raw for raw in lines[:start] if raw.strip()]
    if not preceding:
        return "", "", ""
    last = preceding[-1]
    label = _clean(last).rstrip(":")
    parts = _segments(last)
    if len(parts) == 2:
        lead = re.fullmatch(r"of (?:various|different|several) (.+) such as:", parts[-1][1], re.I)
        if lead:
            label = lead.group(1).capitalize()
    section, topic = "", ""
    for index, raw in enumerate(preceding[:-1]):
        next_raw = preceding[index + 1]
        line, following = _clean(raw), _clean(next_raw)
        same_margin = len(raw) - len(raw.lstrip()) <= len(next_raw) - len(next_raw.lstrip()) + 3
        number = SECTION.fullmatch(line)
        subnumber = re.match(r"^\d+\s*\.\s*\d", line)
        if number and not subnumber and (not _marker(following) or not section):
            if SUBHEADING.fullmatch(following.rstrip(":")) and section:
                topic = number.group(1)
            else:
                section, topic = number.group(1), ""
        elif number and subnumber:
            topic = number.group(1)
        elif (
            same_margin and short_heading(line) and not _is_boundary(line) and not _marker(line)
            and SUBHEADING.fullmatch(following.rstrip(":"))
        ):
            topic = line
    label_section = SECTION.fullmatch(_clean(last))
    if label_section:
        return label_section.group(1), "", ""
    if len(preceding) >= 2:
        latest_topic = bullet_text(_clean(preceding[-2]))
        if latest_topic and latest_topic.istitle() and short_heading(latest_topic) and label.casefold() in {"example", "examples"}:
            topic = latest_topic
    return section, topic, label


def _sequence_is_procedure(entries, heading, *, explicit_labels=False):
    title = _strip_section_number(heading)
    if re.match(r"^how to use (?:this|the) (?:pdf|guide|document|book|chapter|manual)", title, re.I):
        return False
    if explicit_labels or STEPS_HEADING.fullmatch(title):
        return len(entries) >= 2
    return (
        len(entries) >= 3 and not LIST_HEADING.fullmatch(title)
        and all(ACTION.match(entry) for entry in entries)
    )


def _indented_list(lines, heading_index):
    raw = lines[heading_index]
    if not raw.strip().endswith(":") or not short_heading(_clean(raw)):
        return []
    indent = len(raw) - len(raw.lstrip())
    entries = []
    for raw in lines[heading_index + 1:]:
        text = _clean(raw)
        if not text or len(raw) - len(raw.lstrip()) < indent + 4:
            break
        if _marker(raw) or _is_boundary(text) or "=" in text:
            return []
        entries.append(text)
    return entries


def find_list_candidates(page_text, page_number):
    """Use each marked list's local heading and preserve enclosing subtopics."""
    lines = (page_text or "").splitlines()
    if is_non_instructional_page(lines) or _is_question_page(lines):
        return []
    tables = list(spaced_tables(lines))
    found = [
        _candidate(title, page_number, items=[_entry(row[col]) for row in table.rows])
        for table in tables if table.kind == "pros_cons"
        for col, title in enumerate(table.columns)
    ]
    lines = without_tables(lines, tables)
    runs = list(_list_runs(lines))
    runs.extend(
        (index + 1, entries, None)
        for index in range(len(lines))
        if len(entries := _indented_list(lines, index)) >= 2
    )
    for start, entries, number in sorted(runs):
        if number is not None and _worked_numbered_run(lines, start):
            continue
        section, topic, label = _list_context(lines, start)
        if (
            len(entries) < 2 or label and _is_furniture(label)
            or number is not None and _sequence_is_procedure(entries, label)
        ):
            continue
        if number is not None and (number != 1 or any(_step_table_header(line) for line in lines[:start])):
            continue
        previous_bullet = bullet_text(label)
        if previous_bullet and next(
            (raw.rstrip() for raw in reversed(lines[:start]) if raw.strip()), ""
        ).endswith(":"):
            label = previous_bullet
        elif label.endswith((".", "!", "?", ";")) or _marker(label):
            label = ""
        if CALLOUT.fullmatch(label):
            continue
        label = _strip_section_number(label)
        parent = topic or section
        title = f"{parent} \u2014 {label}" if parent and label and parent != label else (label or parent)
        if not title or label and "=" in label:
            continue
        item = _candidate(title, page_number, items=[_entry(entry) for entry in entries[:MAX_ITEMS]])
        if section and label.casefold().startswith("during "):
            item["_comparison_group"] = (section, label, "Response")
        elif section and topic and label and SUBHEADING.fullmatch(label):
            item["_comparison_group"] = (section, topic, label)
        found.append(item)

    for index, raw in enumerate(lines):
        if not LIST_HEADING.fullmatch(_clean(raw)):
            continue
        items = _collect_plain_list_entries(lines, index)
        if len(items) >= 2:
            found.append(_candidate(_strip_section_number(_clean(raw)), page_number, items=items))
    return found


def _collect_numbered_steps(lines, start):
    steps = []
    current = None
    expected = None
    first = ORDINAL.fullmatch(_clean(lines[start]))
    explicit = bool(first and first.group(1))
    continuation_lines = 0
    index = start
    while index < len(lines):
        line = _clean(lines[index])
        index += 1
        if not line or _is_furniture(line):
            continue
        match = ORDINAL.fullmatch(line)
        if match is None:
            only = ONLY_NUMBER.fullmatch(line)
            if only and index < len(lines):
                following = _clean(lines[index])
                if following and not _is_boundary(following):
                    number, title = int(only.group(1)), following
                    index += 1
                else:
                    break
            else:
                if (
                    current is None or _is_boundary(line)
                    or explicit and re.match(r"^(?:therefore,|we (?:can )?conclude)", line, re.I)
                ):
                    break
                continuation_lines += 1
                if continuation_lines > (9 if explicit else 3):
                    break
                current["description"] = (
                    (current["description"] + " " + line).strip()
                )[:500]
                continue
        else:
            number, title = int(match.group(2)), match.group(3)
        if expected is None:
            expected = number
        if number != expected or len(title) > 255:
            break
        if current is not None:
            steps.append(current)
        current = {"text": title, "description": ""}
        expected += 1
        continuation_lines = 0
        if len(steps) >= MAX_ITEMS:
            break
    if current is not None and len(steps) < MAX_ITEMS:
        steps.append(current)
    return steps


def _strip_section_number(title):
    return re.sub(r"^\d+(?:\.\d+)*[.)]?\s+", "", title).rstrip(":")


def _table_header_key(value):
    return re.sub(r"[^a-z]+", " ", _clean(value).casefold()).strip()


def _step_table_header(raw):
    """Return aligned header columns only for an explicitly numbered step table."""
    segments = _segments(raw)
    if len(segments) < 2:
        return None
    if _table_header_key(segments[0][1]) not in STEP_TABLE_FIRST_COLUMNS:
        return None
    return segments


def _step_table_title(lines, header_index):
    """Prefer the section name printed above a table, never its column labels."""
    for raw in reversed(lines[max(0, header_index - 6):header_index]):
        title = _strip_section_number(_clean(raw)).rstrip(":")
        if not title or _is_furniture(title) or _step_table_header(raw):
            continue
        if STEPS_HEADING.fullmatch(title):
            return title[:255]
        if _is_boundary(title) or ORDINAL.fullmatch(title):
            break
        if title.endswith((".", "!", "?")) or len(title.split()) > 18:
            continue
        return title[:255]
    return "Steps"


def _table_step_candidate(lines, header_index, page_number):
    """Turn a numbered Step/Action table into one editable steps suggestion."""
    header = _step_table_header(lines[header_index])
    if not header:
        return None
    starts = [position for position, _ in header]
    second_start = starts[1]
    third_start = starts[2] if len(starts) > 2 else None
    delimiter = "\t" if "\t" in lines[header_index] else "|" if "|" in lines[header_index] else ""
    steps, current = [], None
    expected = 1

    for raw in lines[header_index + 1:]:
        line = _clean(raw)
        if not line or _is_furniture(line):
            continue
        if _is_boundary(line) and not ORDINAL.fullmatch(line):
            break

        if delimiter:
            cells = [_clean(cell) for cell in raw.split(delimiter)]
            number_cell = cells[0] if cells else ""
            action = cells[1] if len(cells) > 1 else ""
            detail = " ".join(cell for cell in cells[2:] if cell)
        else:
            number_cell = _clean(raw[:second_start])
            action = _clean(
                raw[second_start:third_start] if third_start is not None else raw[second_start:]
            )
            detail = _clean(raw[third_start:]) if third_start is not None else ""
        number = ONLY_NUMBER.fullmatch(number_cell)
        if number:
            if int(number.group(1)) != expected or not action:
                break
            if current:
                steps.append(current)
            current = {"text": action[:255], "description": detail[:500]}
            expected += 1
            if len(steps) >= MAX_ITEMS:
                break
            continue

        # A continuation should stay beneath the action columns. A line that
        # starts in the number column marks the end of this compact table.
        if current and not number_cell and (action or detail):
            continuation = " ".join(part for part in (action, detail) if part)
            current["description"] = (
                f"{current['description']} {continuation}".strip()
            )[:500]
            continue
        break

    if current and len(steps) < MAX_ITEMS:
        steps.append(current)
    if len(steps) < 2:
        return None
    return _candidate(
        _step_table_title(lines, header_index), page_number, steps=steps,
    )


def _worked_action_steps(lines, normalised, page_number):
    """Use action headings with supporting work on a solution slide."""
    headings = []
    for index, raw in enumerate(lines):
        line = _clean(raw)
        question = QUESTION.fullmatch(line)
        title = taught_heading((question.group(1) or "") if question else line)
        if title and ACTION.match(title) and not re.search(r"\bcan be\b|:\s+\w", title):
            headings.append((index, title))
    if not 2 <= len(headings) <= MAX_ITEMS:
        return None
    steps = []
    for index, (start, title) in enumerate(headings):
        end = headings[index + 1][0] if index + 1 < len(headings) else len(lines)
        details = [
            value for raw in normalised[start + 1:end]
            if (value := _clean(raw)) and not _is_furniture(value)
            and not CALLOUT.fullmatch(value)
        ]
        if not details:
            return None
        steps.append({"text": title[:255], "description": " ".join(details)[:500]})
    return _candidate(steps[-1]["text"], page_number, steps=steps)


def _ordered_actions(lines, page_number):
    """Recognise tightly linked actions phrased as bullets rather than Step 1/2."""
    for start, entries, number in _list_runs(lines):
        if number is not None or len(entries) < 2 or not all(ACTION.match(entry) for entry in entries):
            continue
        _, topic, label = _list_context(lines, start)
        preceding = [_clean(raw) for raw in lines[:start] if raw.strip()]
        if not topic and len(preceding) > 1:
            topic = taught_heading(preceding[-2])
        if not (STEPS_HEADING.fullmatch(label) or re.match(r"^first\b", entries[0], re.I)
                or re.match(r"^borrow\b", entries[0], re.I) and re.match(r"^invest\b", entries[1], re.I)):
            continue
        if topic or label:
            yield _candidate(topic or label, page_number, steps=[_entry(entry) for entry in entries[:MAX_ITEMS]])


COMPLEMENT_EXAMPLE = re.compile(
    r"^(?P<label>[A-Za-z][\w -]{3,65})\s*[:=]\s*"
    r"(?P<base>\d{1,6}(?:\.\d{1,6})?%?)\s*(?:[×*]\s*)?\(?\s*1\s*[-−]\s*"
    r"(?P<rate>\d{1,6}(?:\.\d{1,6})?%?)\s*\)?\s*=\s*(?P<after>\d{1,6}(?:\.\d{1,6})?)\s*%$",
    re.I,
)


def _complement_examples(lines):
    """Keep worked examples with a stated result consistent with the inputs."""
    def percentage(value):
        if value.endswith("%"):
            return Decimal(value[:-1])
        return Decimal(value) * 100

    for raw in lines:
        match = COMPLEMENT_EXAMPLE.fullmatch(_clean(raw))
        if not match:
            continue
        base = percentage(match["base"])
        rate = percentage(match["rate"])
        after = Decimal(match["after"])
        if 0 <= rate <= 100 and (base * (1 - rate / 100)).quantize(Decimal(1).scaleb(after.as_tuple().exponent)) == after:
            yield match["label"].strip().capitalize(), base, rate, after


def _worked_numbered_run(lines, start):
    """Keep a contiguous numbered calculation and its indented explanations."""
    if start >= len(lines):
        return []
    first = ORDINAL.fullmatch(_clean(lines[start]))
    if not first or int(first[2]) != 1:
        return []
    indent = len(lines[start]) - len(lines[start].lstrip())
    chunks = []
    for raw in lines[start:]:
        text = _clean(raw)
        if not text or len(_segments(raw)) != 1 or _is_furniture(text):
            break
        if match := ORDINAL.fullmatch(text):
            if int(match[2]) != len(chunks) + 1 or len(chunks) >= MAX_ITEMS:
                break
            chunks.append(match[3])
        elif chunks and len(raw) - len(raw.lstrip()) > indent:
            chunks[-1] += " " + text
        else:
            break
    numeric = re.compile(r"[×÷≈]|\d\s*%|(?:=|[+*/])\s*[-−]?[A-Z]?\d")
    if len(chunks) < 2 or sum(bool(numeric.search(chunk)) for chunk in chunks) < 2:
        return []
    steps = []
    for chunk in chunks:
        question = re.match(r"^(Q\d+)\s*[·:.-]\s*", chunk, re.I)
        if question:
            chunk = chunk[question.end():]
        label, sep, body = chunk.partition(". ")
        if sep and len(label.split()) <= 8 and not numeric.search(label):
            steps.append({"text": label[:255], "description": body[:500]})
        else:
            steps.append(_entry(chunk))
        steps[-1]["question"] = question[1] if question else ""
    return steps


def find_step_candidates(page_text, page_number, *, normalised_lines=None):
    """Keep actionable sequences and step tables apart from numbered lists."""
    lines = (page_text or "").splitlines()
    if is_non_instructional_page(lines) or _is_question_page(lines):
        return []
    found = []
    step_lines = normalised_lines if normalised_lines is not None else lines
    worked_lines = without_tables(lines, spaced_tables(lines))
    for index, raw in enumerate(lines):
        if _step_table_header(raw):
            table = _table_step_candidate(lines, index, page_number)
            if table:
                found.append(table)

    for index, raw in enumerate(lines):
        first = ORDINAL.fullmatch(_clean(raw))
        if first is None:
            continue
        number = int(first.group(2))
        previous = [_clean(line) for line in lines[:index] if line.strip() and not _is_furniture(line)]
        if number > 1 and previous:
            continue
        worked = _worked_numbered_run(worked_lines, index)
        steps = worked or _collect_numbered_steps(step_lines, index)
        if number > 1:
            if len(steps) >= 2 and all(ACTION.match(step["text"]) for step in steps):
                found.append(_candidate(
                    "Continued steps", page_number, steps=steps, _continuation_start=number,
                ))
            continue
        title = next(
            (
                QUESTION.fullmatch(line).group(1) if QUESTION.fullmatch(line) else _strip_section_number(line)
                for line in reversed(previous)
                if (
                    STEPS_HEADING.fullmatch(_strip_section_number(line))
                    or taught_heading(line) and not QUESTION.fullmatch(line)
                    or QUESTION.fullmatch(line) and QUESTION.fullmatch(line).group(1)
                ) and not CALLOUT.fullmatch(line)
            ),
            "Worked procedure",
        )
        if found and any(_step_table_header(line) for line in lines[:index]):
            continue
        if steps and (asset := re.match(r"^for ([^,]+), (?:a |the )?model\b", title, re.I)):
            title = f"{asset.group(1).capitalize()}: {steps[-1]['text']}"
        elif title == "Worked procedure" or title.casefold().startswith("using "):
            title = steps[-1]["text"] if steps else title
        if worked:
            title = next((taught_heading(line) for line in reversed(previous)
                          if line[0].isupper() and not re.search(r"[.!?]\s", line)
                          and taught_heading(line)), title)
            groups = [(question, list(entries)) for question, entries in groupby(steps, key=lambda step: step["question"])]
            for step in steps:
                step.pop("question")
            if len(groups) > 1 and all(question and len(group) >= 2 for question, group in groups):
                found.extend(_candidate(f"{title} ({question})", page_number, steps=group)
                             for question, group in groups)
            else:
                found.append(_candidate(title, page_number, steps=steps))
        elif _sequence_is_procedure([step["text"] for step in steps], title, explicit_labels=bool(first.group(1))):
            found.append(_candidate(title, page_number, steps=steps))
    _, solution = exercise_context(lines)
    if solution and not found:
        worked = _worked_action_steps(lines, step_lines, page_number)
        if worked:
            found.append(worked)
        elif inferred := _ranked_outcome_steps(lines, page_number):
            found.append(inferred)
    if not solution:
        found.extend(_ordered_actions(lines, page_number))
        if checks := _conditional_check_steps(lines, page_number):
            found.append(checks)
        found.extend(_stated_action_chains(lines, page_number))
        for label, _, _, _ in _complement_examples(lines):
            found.append(_candidate(f"Calculate {label.lower()}", page_number, steps=[
                {"text": "Identify the starting percentage", "description": ""},
                {"text": "Calculate the proportion retained", "description": "Subtract the reduction rate from one."},
                {"text": "Multiply the starting percentage by the retained proportion", "description": ""},
            ]))
    return found


def _note_body(lines, start, initial=""):
    content = [initial] if initial else []
    for raw in lines[start:]:
        line = _clean(raw)
        if not line:
            if content and not content[-1].endswith(":"):
                break
            continue
        if _is_boundary(line) and not (not content and line.endswith(":") and not CALLOUT.fullmatch(line)):
            break
        if (
            content and line[0].isupper() and short_heading(line)
            and not bullet_text(line) and not content[-1].endswith(("→", ",", ":"))
        ):
            break
        content.append(line)
        if sum(len(part) for part in content) > 3000:
            break
    return " ".join(content).strip()[:3000]


def find_note_candidates(page_text, page_number):
    """Keep contextual callouts and explicit interpretations as notes."""
    lines = (page_text or "").splitlines()
    if is_non_instructional_page(lines) or _is_question_page(lines):
        return []
    tables = list(spaced_tables(lines))
    found = [
        _candidate(row[0], page_number, content=row[1])
        for table in tables if table.kind == "terms" for row in table.rows
    ]
    found.extend(
        _candidate(f"Quiz {row[0]}", page_number, content=f"{row[1]}. {row[2]}")
        for table in tables if table.kind == "quiz" and len(table.columns) == 3
        and table.columns[1].casefold() == "answer"
        for row in table.rows if re.match(r"^\d", row[0])
    )
    lines = without_tables(lines, tables)
    current_topic, local_topic = "", ""
    _, solution = exercise_context(lines)
    grouped = {}
    previous = ""
    for index, raw in enumerate(lines):
        line = _clean(raw)
        if not line:
            continue
        if len(_segments(raw)) > 1 or _is_furniture(line):
            continue
        context, previous = previous, line
        topic = SECTION.fullmatch(line)
        if topic:
            current_topic, local_topic = topic.group(1), ""
            continue
        outcome = re.match(r"^Answer [A-H][.:]\s+(.+)", line)
        if outcome:
            content = _note_body(lines, index + 1, outcome[1])
            question = next((_clean(raw) for raw in reversed(lines[:index])
                             if re.match(r"^Q(?:uestion\s+)?\d+\s*[·:.-]", _clean(raw), re.I)), "")
            found.append(_candidate(question or local_topic or current_topic or "Worked answer", page_number, content=content))
            continue
        example = re.fullmatch(r"(.{3,65}?)\s+(?:example|case)[.:]?\s*(.*)", line, re.I)
        if example and re.fullmatch(r"[A-Z][\w'-]*(?: [\w'-]+){0,3}", example[1]):
            content = _note_body(lines, index + 1, example[2])
            if re.search(r"\d", content) and len(content) >= 45:
                found.append(_candidate(f"{example[1]} worked example", page_number, content=content))
                continue
        labelled_case = re.fullmatch(r"([A-Za-z][\w /'-]{2,40})\s+·\s+([A-Z][\w &'-]{2,35})", line)
        if labelled_case and not re.match(r"^(?:section|chapter|quiz|learning unit)", line, re.I):
            content = _note_body(lines, index + 1)
            if len(content) >= 60 and re.search(r"\d", content):
                found.append(_candidate(f"{labelled_case[2]} - {labelled_case[1]}", page_number, content=content))
                continue
        if context.casefold().startswith("question:") and line.casefold().startswith("answer:"):
            answer = _note_body(lines, index + 1, line.split(":", 1)[1].strip())
            if answer:
                found.append(_candidate(context.split(":", 1)[1].strip(), page_number, content=answer))
            continue
        if line.casefold().startswith("example:") and len(line.split()) >= 10:
            body = _note_body(lines, index + 1, line.split(":", 1)[1].strip())
            if len(body) >= 50:
                found.append(_candidate(f"{local_topic or current_topic or 'Worked example'} — Example", page_number, content=body))
            continue
        match = CALLOUT.fullmatch(line)
        if match:
            label = match.group("label").replace(";", ":")
            body = _note_body(lines, index + 1, match.group("body") or "")
            context_start = next((j for j in range(index + 1, min(index + 5, len(lines))) if lines[j].strip()), None)
            if not match.group("body") and context_start is not None:
                if listing := _indented_list(lines, context_start):
                    body = f"{_clean(lines[context_start])} {' '.join(listing)}"
            if label.casefold() == "important data issue" and body.endswith("Smoothed"):
                effects = next((i for i in range(index + 1, min(len(lines), index + 8))
                                if _clean(lines[i]).casefold() == "result:"), None)
                if effects is not None and (result := _indented_list(lines, effects)):
                    body = f"{body}. Effects: {' '.join(result)}"
            if len(body) < 20 or body.endswith(":"):
                continue
            if current_topic and label.casefold() in {"tl:dr", "tldr", "interpretation", "exam trap"}:
                grouped.setdefault(current_topic, []).append(f"{label}: {body}")
            else:
                context = local_topic if label.casefold() == "implication" else current_topic
                title = f"{context} \u2014 {label}" if context else label.capitalize()
                found.append(_candidate(title, page_number, content=body))
        elif INTERPRETIVE.match(bullet_text(line) or line) and not CALLOUT.fullmatch(context):
            content = _note_body(lines, index + 1, bullet_text(line) or line)
            if len(content) >= 20:
                title = local_topic or current_topic or "Takeaway"
                if solution and (result := re.match(r"^therefore,\s*(.{5,90}?)\s*=", content, re.I)):
                    title = result.group(1).strip().capitalize()
                found.append(_candidate(title, page_number, content=content))
        elif not ORDINAL.fullmatch(line) and not _is_boundary(line) and (topic := taught_heading(line)):
            if not re.match(r"^questions?\s*\d+", topic, re.I):
                local_topic = topic
    for topic, parts in grouped.items():
        found.append(_candidate(f"{topic} notes", page_number, content="\n\n".join(parts)))
    for label, base, rate, after in _complement_examples(lines):
        adjustment = re.fullmatch(r"After[ -](\w+) (.+)", label, re.I)
        starting = f"pre-{adjustment[1]} {adjustment[2]}" if adjustment else "starting percentage"
        rate_name = f"{adjustment[1]} rate" if adjustment else "reduction rate"
        found.append(_candidate(
            f"{label}: {base.normalize():f}% before adjustment", page_number,
            content=f"A {starting} of {base.normalize():f}% becomes {after:f}% at a {rate_name} of {rate.normalize():f}%.",
        ))
    return found


def _table_title(lines, header_index, first_column):
    for raw in reversed(lines[max(0, header_index - 6):header_index]):
        title = _clean(raw)
        question = QUESTION.fullmatch(title)
        if question and question.group(1):
            return question.group(1)
        if COMPARISON_HEADING.fullmatch(title):
            return title
    return f"{first_column.capitalize()} comparison" if first_column else "Comparison"


def _table_candidate(lines, header_index, page_number):
    header_segments = _segments(lines[header_index])
    if any(bullet_text(part) or part.endswith(")") and "(" not in part for _, part in header_segments):
        return None
    if len(header_segments) == 3:
        first_column, *headers = [text for _, text in header_segments]
        if _table_header_key(first_column) not in TABLE_FIRST_COLUMNS:
            return None
        starts = [position for position, _ in header_segments[1:]]
    elif len(header_segments) == 2:
        # A matrix can leave the row-header column blank. Require the two
        # column titles to be indented above real row labels.
        starts = [position for position, _ in header_segments]
        if starts[0] < 5 or starts[1] - starts[0] < 12:
            return None
        first_column = ""
        headers = [text for _, text in header_segments]
    else:
        return None

    rows, current = [], None
    header_wrapped = False
    for raw in lines[header_index + 1:]:
        if not raw.strip():
            if current:
                break
            continue
        left, middle, right = _comparison_cells(raw, starts)
        if (left and _is_boundary(left) and not (middle or right)) or _step_table_header(raw):
            break
        if left and (middle or right):
            if current and all(current["cells"]):
                rows.append(current)
                if len(rows) >= MAX_ITEMS:
                    current = None
                    break
            current = {"name": left[:255], "cells": [middle[:2000], right[:2000]]}
        elif not left and (middle or right):
            if current:
                for index, segment in enumerate((middle, right)):
                    if segment:
                        current["cells"][index] = f"{current['cells'][index]} {segment}".strip()[:2000]
            elif not rows and middle and right and not bullet_text(middle) and not bullet_text(right):
                headers = [f"{name} {tail}" for name, tail in zip(headers, (middle, right))]
                header_wrapped = True
            else:
                break
        else:
            break
    if current and all(current["cells"]) and len(rows) < MAX_ITEMS:
        rows.append(current)
    if len(rows) < 2:
        return None
    if not first_column and not header_wrapped and not all(
        SUBHEADING.fullmatch(row["name"].rstrip(":")) for row in rows
    ):
        return None
    return _candidate(
        _table_title(lines, header_index, first_column), page_number,
        columns=[header[:255] for header in headers], rows=rows,
    )


def group_comparisons(lists):
    """Compare parallel groups under the same section, including across pages."""
    sections = {}
    for item in lists:
        context = item.pop("_comparison_group", None)
        if not context:
            continue
        section, topic, label = context
        groups = sections.setdefault(section, {})
        groups.setdefault(topic, {})[label] = item

    for section, topics in sections.items():
        pairs = (
            zip(topics.items(), list(topics.items())[1:])
            if len(topics) > 3 else combinations(topics.items(), 2)
        )
        for (left, first), (right, second) in pairs:
            labels = [label for label in first if label in second]
            if not labels:
                continue
            rows = []
            for label in labels:
                cells = [
                    "\n".join(
                        f"\u2022 {entry['text']}: {entry['description']}" if entry["description"]
                        else f"\u2022 {entry['text']}" for entry in side[label]["items"]
                    )[:2000] for side in (first, second)
                ]
                rows.append({"name": label[:255], "cells": cells})
            items = [side[label] for side in (first, second) for label in labels]
            yield _candidate(
                f"{section}: {left} vs {right}", min(item["page"] for item in items),
                columns=[left[:255], right[:255]], rows=rows,
                **({"source": "image"} if any(item.get("source") == "image" for item in items) else {}),
            )


def _paired_comparison(lines, heading_index, page_number):
    pairs, current = [], None
    for raw in lines[heading_index + 1:]:
        line = _clean(raw)
        if not line or _is_furniture(line):
            continue
        if _is_boundary(line):
            break
        bullet = bullet_text(line)
        if bullet and ":" in bullet:
            if current:
                pairs.append(current)
            name, body = bullet.split(":", 1)
            current = [name.strip(), body.strip()]
            if len(pairs) >= 2:
                break
            continue
        if current and not _is_boundary(line) and not current[1].endswith((".", "!", "?")):
            current[1] += " " + line
            continue
        if current:
            break
    if current and len(pairs) < 2:
        pairs.append(current)
    if len(pairs) != 2 or any(not name or not body for name, body in pairs):
        return None
    return _candidate(
        _clean(lines[heading_index]), page_number,
        columns=[pairs[0][0][:255], pairs[1][0][:255]],
        rows=[{"name": "Explanation", "cells": [pairs[0][1][:2000], pairs[1][1][:2000]]}],
    )


def _outcome_comparisons(lines, header_index, page_number):
    """A labelled outcome table compares what happens to each entity."""
    header = _segments(lines[header_index])
    if len(header) != 2 or _table_header_key(header[0][1]) not in TABLE_FIRST_COLUMNS:
        return []
    position, outcome = header[1]
    if not re.match(r"^(?:implications?|outcomes?|responses?|effects?)\b", outcome, re.I):
        return []
    values = {}
    last = ""
    for raw in lines[header_index + 1:]:
        if not raw.strip():
            continue
        label, value = _comparison_cells(raw, (position,))
        if not label and value and last:
            values[last] = f"{values[last]} {value}"[:2000]
            continue
        if not label or not value or _is_boundary(label):
            break
        last = label[:255]
        values[last] = value[:2000]
        if len(values) == MAX_ITEMS:
            break
    title = _table_title(lines, header_index, header[0][1])
    return [
        _candidate(
            f"{title}: {left} vs {right}", page_number, columns=[left, right],
            rows=[{"name": outcome[:255], "cells": [values[left], values[right]]}],
        )
        for left, right in zip(values, list(values)[1:])
    ]


def _pairs(title, entries, page_number):
    """The comparison editor stores two columns per card."""
    for left, right in combinations(entries, 2):
        labels = [label for label in left[1] if label in right[1]]
        if not labels:
            continue
        yield _candidate(
            f"{title}: {left[0]} vs {right[0]}", page_number, columns=[left[0][:255], right[0][:255]],
            rows=[{"name": label[:255], "cells": [left[1][label][:2000], right[1][label][:2000]]} for label in labels],
        )


def _named_heading(line):
    name = taught_heading(line)
    if name and name.casefold() not in {"usually", "typically", "mainly", "examples", "results"} and all(not word[0].islower() or word.casefold() in {"and", "of", "to", "in", "the", "for", "vs"}
                    for word in re.findall(r"[A-Za-z][\w/-]*", name)):
        return name
    return ""


def _paragraph(lines, start):
    content = []
    for raw in lines[start:start + 9]:
        line = _clean(raw)
        if not line:
            if content:
                break
            continue
        if _named_heading(line) or CALLOUT.fullmatch(line) or _is_furniture(line):
            break
        content.append(line)
    return " ".join(content)[:2000]


def _text_comparisons(lines, page_number):
    compact = [_clean(raw) for raw in lines if raw.strip()]
    qualifiers = {
        "linked to": "Drivers", "advantages": "Advantages", "advantage": "Advantages",
        "benefits": "Advantages", "disadvantages": "Limitations", "disadvantage": "Limitations",
        "weaknesses": "Limitations", "limitations": "Limitations", "problems": "Limitations",
    }
    grouped = {}
    for i, line in enumerate(compact[:-1]):
        names = re.split(r"\s+(?:versus|vs\.?)\s+", line.rstrip(":"), maxsplit=1, flags=re.I)
        if len(names) == 2 and all(taught_heading(name) for name in names):
            chosen = []
            for name in names:
                start = next((j for j in range(i + 1, min(len(compact), i + 18))
                              if compact[j].casefold() == name.casefold()), None)
                if start is not None and (body := _paragraph(compact, start + 1)):
                    chosen.append((name, {"Explanation": body}))
            if len(chosen) == 2:
                yield _candidate(line, page_number, columns=[name[:255] for name in names], rows=[
                    {"name": "Explanation", "cells": [item[1]["Explanation"] for item in chosen]},
                ])
        if line.casefold() in {"short-term", "short term"}:
            other = next((j for j in range(i + 2, min(len(compact), i + 6))
                          if compact[j].casefold() in {"long-term", "long term"}), None)
            previous = _named_heading(compact[i - 1]) if i else ""
            if other is not None and previous:
                bodies = [_paragraph(compact, j + 1) for j in (i, other)]
                if all(bodies):
                    yield _candidate(
                        f"{previous}: {line} vs {compact[other]}", page_number,
                        columns=[line, compact[other]],
                        rows=[{"name": "Forecasting use", "cells": bodies}],
                    )
        key = qualifiers.get(line.rstrip(":").casefold())
        if not key:
            continue
        heading = next((
            heading for previous in reversed(compact[max(0, i - 8):i])
            if (heading := _named_heading(previous)) and heading.rstrip(":").casefold() not in qualifiers
        ), "")
        value = _paragraph(compact, i + 1)
        if heading and value:
            grouped.setdefault(heading, {})[key] = value

    title = SECTION.fullmatch(compact[0]) if compact else None
    if len(grouped) >= 2:
        yield from _pairs(title.group(1) if title else "Comparison", list(grouped.items())[:6], page_number)


PERIOD_HEADER = re.compile(r"^(?:.*\bhistorical|current|(?:capital market )?expectations|forecast(?:s)?|projected)$", re.I)
VALUE_END = re.compile(r"(?P<value>[−–+\-]?\d+(?:[.,]\d+)?\s*(?:%|×|bp))\s*$", re.I)


def _metric_name(label):
    label = re.sub(r"\s*\([^)]*\)", "", label)
    label = re.sub(r"\b(?:average|annual|current|expected|year.over.year|equity market|dividend)\s+", "", label, flags=re.I)
    label = re.sub(r"^\d+.year\s+(?=government)", "", label, flags=re.I)
    label = _clean(label).strip(" :").capitalize()
    return {"Inflation": "Inflation rate", "P/e": "P/E"}.get(label, label)


def _period_comparisons(lines, page_number):
    """Read parallel historical, current and forecast columns with matching metrics."""
    for index, raw in enumerate(lines):
        headers = _segments(raw)
        if not 2 <= len(headers) <= 4 or not all(PERIOD_HEADER.fullmatch(name) for _, name in headers):
            continue
        starts = [position for position, _ in headers[1:]]
        metrics = [{} for _ in headers]
        pending = [""] * len(headers)
        for raw in lines[index + 1:index + 34]:
            if not raw.strip():
                continue
            if _is_boundary(_clean(raw)) and len(_segments(raw)) < 2:
                break
            for j, text in enumerate(_comparison_cells(raw, starts)):
                if not text:
                    continue
                pending[j] = f"{pending[j]} {text}".strip()
                match = VALUE_END.search(pending[j])
                if match and ":" in pending[j][:match.start()]:
                    key = _metric_name(pending[j][:match.start()])
                    if key:
                        metrics[j][key] = match["value"]
                    pending[j] = ""
                elif len(pending[j]) > 140:
                    pending[j] = ""
        for item in _pairs("Market data", [(name, values) for (_, name), values in zip(headers, metrics)], page_number):
            if len(item["rows"]) >= 2:
                yield item


def _worked_outcome_comparisons(lines, page_number):
    _, solution = exercise_context(lines)
    if not solution:
        return
    named_outcomes = {}
    heading = ""
    for raw in lines:
        line = re.sub(r"^therefore,\s*", "", _clean(raw), flags=re.I)
        if re.match(r"^calculate .+\bof each\b", line, re.I):
            heading = re.split(r"\bof each\b", line, flags=re.I)[0].removeprefix("Calculate ").removeprefix("the ").strip()
        result = VALUE_END.search(line)
        if not result or "=" not in line:
            continue
        label = line.split("=", 1)[0].strip()
        named = re.fullmatch(r"(.{5,100}?)\s+((?:expected|observed|estimated)\s+.+)", label, re.I)
        if named and re.fullmatch(r"(?:expected|observed|estimated)\s+(?:risk premium|return|cost|yield|value)", named[2], re.I):
            label, metric = named.groups()
        elif heading and line.count("=") > 1 and len(label.split()) >= 3 and re.search(r"[A-Za-z]{3}", label):
            metric = heading
        else:
            continue
        if not any(char in label for char in "():=+*") and not re.match(r"^\d+\.", label):
            metric = metric.capitalize()
            named_outcomes.setdefault(metric, {})[label[:255]] = {metric: result["value"]}
    for metric, entries in named_outcomes.items():
        if len(entries) >= 2:
            yield from _pairs(metric, list(entries.items())[:6], page_number)


def _ranked_outcome_steps(lines, page_number):
    outcomes = list(_worked_outcome_comparisons(lines, page_number))
    if not outcomes:
        return None
    entities = {}
    metric = outcomes[0]["rows"][0]["name"]
    for item in outcomes:
        row = item["rows"][0]
        if row["name"] == metric:
            entities.update(zip(item["columns"], row["cells"]))
    if len(entities) < 3:
        return None
    for index, raw in enumerate(lines):
        line = _clean(raw)
        if not re.search(r"\b(?:highest|lowest|greatest|smallest)\b", line, re.I):
            continue
        # Use the slide's stated selection rule and require it to name one of
        # the entities whose outcome was explicitly printed.
        explanation = _note_body(lines, index + 1, line)
        if any(name.casefold() in explanation.casefold() for name in entities):
            values = "; ".join(f"{name}: {value}" for name, value in entities.items())
            return _candidate(f"Compare {metric.lower()}", page_number, steps=[
                {"text": f"Calculate {metric.lower()} for each option", "description": values[:500]},
                {"text": "Compare the results using the stated criterion", "description": explanation[:500]},
            ])
    return None


def _labelled_table_rows(lines, starts):
    """Join wrapped cells without letting text spill into its neighbour."""
    rows = []
    for raw in lines:
        if not raw.strip():
            if rows:
                break
            continue
        cells = _comparison_cells(raw, starts)
        if cells[0] and any(cells[1:]):
            rows.append(cells)
            if len(rows) >= MAX_ITEMS:
                break
        elif rows and not cells[0] and any(cells[1:]):
            for i, text in enumerate(cells[1:], 1):
                if text:
                    joiner = "" if rows[-1][i].endswith("-") and text[0].islower() else " "
                    rows[-1][i] = f"{rows[-1][i]}{joiner}{text}".strip()
        else:
            break
    return rows


CONTRAST_MODIFIERS = (
    {"high", "low"}, {"higher", "lower"}, {"highly", "less"}, {"more", "less"},
    {"longer", "shorter"}, {"long-term", "short-term"}, {"before", "after"},
    {"pre", "post"}, {"baseline", "treatment"}, {"control", "experimental"},
    {"active", "passive"}, {"strategic", "tactical"}, {"static", "dynamic"},
    {"advantages", "disadvantages"}, {"benefits", "drawbacks"},
    {"similarities", "differences"},
)
ROW_ENTITY_NAMES = TABLE_FIRST_COLUMNS | {
    "category", "type", "class", "condition", "country", "region", "provider",
    "investor", "method", "item", "material", "component", "substance", "resource",
    "group", "treatment", "process", "organism", "compound", "parameter", "sample",
}
AGGREGATE_ROWS = {"total", "subtotal", "grand total", "overall"}


def _contrasting_labels(left, right):
    first, _, left_subject = left.casefold().partition(" ")
    second, _, right_subject = right.casefold().partition(" ")
    return left_subject == right_subject and {first, second} in CONTRAST_MODIFIERS


def _labelled_metric_table(keys, labels):
    subject, metric = keys
    return bool(
        subject and (
            subject in ROW_ENTITY_NAMES or subject.split()[-1] in ROW_ENTITY_NAMES
        )
        and metric not in GLOSSARY_MEANING_HEADERS and len(metric.split()) <= 7
        and not (
            subject in TABLE_FIRST_COLUMNS
            and re.match(r"^(?:implications?|outcomes?|responses?|effects?)\b", metric)
        )
        and short_heading(labels[1])
    )


def _layout_comparisons(lines, page_number):
    """Read labelled grids, opposing columns, and tables with multiple options."""
    for i, raw in enumerate(lines):
        header = _segments(raw)
        labels = [value.rstrip(":") for _, value in header]
        keys = tuple(_table_header_key(value) for value in labels)
        if len(header) == 2:
            why_not = all(re.fullmatch(r"why not [a-z0-9]+\??", label, re.I) for label in labels)
            contrast = why_not or _contrasting_labels(*labels)
            mapping = _labelled_metric_table(keys, labels)
            if not contrast and not mapping:
                continue
            rows = _labelled_table_rows(lines[i + 1:i + 26], [header[1][0]])
            if len(rows) < 2:
                continue
            if contrast:
                yield _candidate(f"{labels[0]} vs {labels[1]}", page_number, columns=labels, rows=[{
                    "name": "Reasons" if why_not else "Details",
                    "cells": ["\n".join(row[col] for row in rows)[:2000] for col in range(2)],
                }])
                continue
            rows = [
                (subject, value) for subject, value in rows
                if subject.casefold().rstrip(":") not in AGGREGATE_ROWS
            ]
            grouped = {}
            for subject, value in rows:
                grouped.setdefault(value, []).append(subject)
            if len(grouped) < len(rows) and 2 <= len(grouped) <= 4 and keys[1].split()[-1] in {
                "location", "category", "classification", "type",
            }:
                entries = [(name, {labels[0]: "\n".join(members)}) for name, members in grouped.items()]
                yield from _pairs(labels[1], entries, page_number)
            else:
                entries = [(label, {labels[1]: value}) for label, value in rows]
                for first, second in zip(entries, entries[1:]):
                    if first[1] != second[1]:
                        yield from _pairs(labels[1], (first, second), page_number)
            continue

        if not 3 <= len(header) <= 6:
            continue
        glossary = keys[0] in GLOSSARY_TERM_HEADERS and keys[1] in GLOSSARY_MEANING_HEADERS
        named_rows = glossary or keys[0] in ROW_ENTITY_NAMES - TABLE_FIRST_COLUMNS
        named_columns = len(header) >= 4 and keys[0] in TABLE_FIRST_COLUMNS
        if not (named_rows or named_columns):
            continue
        starts = [position for position, _ in header[1:]]
        rows = _labelled_table_rows(lines[i + 1:i + 26], starts)
        if len(rows) < 2:
            continue
        if named_rows:
            entries = [
                (row[0], {name: value for name, value in zip(labels[1:], row[1:]) if value})
                for row in rows
                if row[0].casefold().rstrip(":") not in AGGREGATE_ROWS
            ]
            for first, second in zip(entries, entries[1:]):
                for item in _pairs(f"{labels[0]} comparison", (first, second), page_number):
                    if glossary or len(item["rows"]) >= 2:
                        yield item
        else:
            title = _table_title(lines, i, labels[0])
            entries = [
                (label, {row[0]: row[col] for row in rows if row[col]})
                for col, label in enumerate(labels[1:], 1)
            ]
            for item in _pairs(title, entries, page_number):
                if len(item["rows"]) >= 2:
                    yield item


def _conditional_check_steps(lines, page_number):
    """Convert an explicit check-and-act rule into a procedure with its evidence."""
    for index, raw in enumerate(lines):
        intro = _clean(raw)
        if not (check_phrase := re.search(
            r"\b(?:look|check) for ((?:(?:material|significant) )?changes in|evidence of|problems with)\s*:$",
            intro, re.I,
        )):
            continue
        checks = []
        for raw in lines[index + 1:index + 12]:
            line = _clean(raw)
            if not line:
                continue
            mark = _marker(raw)
            if not mark or not short_heading(mark[1]):
                break
            checks.append(mark[1])
        if len(checks) < 2:
            continue
        follow = [_clean(raw) for raw in lines[index + 1:index + 18] if raw.strip()]
        condition = next((i for i, text in enumerate(follow) if re.match(r"^if any\b", text, re.I)), None)
        if condition is None or condition + 1 >= len(follow):
            continue
        action = follow[condition + 1]
        if not ACTION.match(action):
            continue
        summary = re.split(r"\s+because\s+|[.;]", action, maxsplit=1, flags=re.I)[0]
        return _candidate(f"When to {summary[:1].lower() + summary[1:]}", page_number, steps=[
            {"text": f"Check for {check_phrase[1].lower()} {check[:1].lower() + check[1:]}", "description": ""}
            for check in checks
        ] + [{"text": action[:255], "description": follow[condition][:500]}])
    return None


NOMINAL_ACTIONS = {
    "sale": "Sell", "addition": "Add", "removal": "Remove", "heating": "Heat",
    "cooling": "Cool", "mixing": "Mix", "washing": "Wash", "separation": "Separate",
    "filtration": "Filter", "measurement": "Measure", "inspection": "Inspect",
}


def _stated_action_chains(lines, page_number):
    """Retain procedures with an explicit order or a stated intermediate result."""
    compact = [
        sentence for raw in lines if raw.strip()
        for sentence in re.split(
            r"(?<=[.!?])\s+(?=(?:first|next|then|finally|afterwards)\b)", _clean(raw), flags=re.I,
        )
    ]
    for index, line in enumerate(compact):
        if re.match(r"^first[,:]?\s+", line, re.I):
            steps = []
            for position, item in enumerate(compact[index:index + 10]):
                signal = r"first" if not position else r"next|then|finally|afterwards"
                match = re.fullmatch(rf"(?:{signal})[,:]?\s+(.+)", item, re.I)
                if not match or not ACTION.match(match[1]):
                    break
                steps.append(_entry(match[1][:1].upper() + match[1][1:]))
            if len(steps) >= 2:
                heading = taught_heading(compact[index - 1]) if index else ""
                yield _candidate(heading or "Procedure", page_number, steps=steps)

        if not re.search(r"\bis the deliberate\b", line, re.I):
            continue
        paragraph = " ".join(compact[index:index + 3])
        match = re.match(
            r"([^:?.=]{3,70}?) is the deliberate (\w+) of (.{3,100}?) "
            r"to (?:produce|generate|create|obtain) (.{3,90}?) that can be used to (.{5,140}?)\.",
            paragraph, re.I,
        )
        if match and (verb := NOMINAL_ACTIONS.get(match[2].casefold())) and ACTION.match(match[5]):
            outcome = match[4]
            yield _candidate(match[1], page_number, steps=[
                {"text": f"{verb} {match[3]}", "description": f"This produces {outcome}."},
                {"text": match[5][:1].upper() + match[5][1:], "description": f"Use {outcome}."},
            ])


def _heading_words(text):
    return [word.removesuffix("s") for word in re.findall(r"[a-z]+", text.casefold())]


def _subsection_comparisons(lines, page_number):
    """Read comparable descriptions and repeated attributes under paired headings."""
    compact = [_clean(raw) for raw in lines if raw.strip()]
    descriptions = []
    for index, label in enumerate(compact[:-1]):
        if (heading := re.fullmatch(r"(.{5,90}) \(([A-Z]{2,8})\)", label)) and taught_heading(label):
            first_line = compact[index + 1]
            if first_line.startswith(heading[2] + " "):
                body = _note_body(compact[index + 1:index + 5], 1, first_line)
                descriptions.append((heading[1], label, body))
        sides = re.split(r"\s+(?:versus|vs\.?)\s+", label, maxsplit=1, flags=re.I)
        if len(sides) != 2 or not all(_heading_words(side) for side in sides):
            continue
        entries = []
        for side in sides:
            words = _heading_words(side)
            for start in range(index + 1, min(index + 16, len(compact))):
                name = compact[start]
                if not taught_heading(name) or _heading_words(name)[:len(words)] != words:
                    continue
                metrics = {}
                for data in compact[start + 1:start + 7]:
                    match = re.fullmatch(r"([^:=?]{2,65})\s*[:=]\s*(.+)", data)
                    if not match:
                        break
                    key = re.sub(r"^(?:equivalent|corresponding)\s+", "", match[1], flags=re.I)
                    metrics[key.strip().capitalize()] = match[2]
                if metrics:
                    entries.append((name, metrics))
                    break
        if len(entries) == 2 and entries[0][0] != entries[1][0]:
            yield from _pairs(label, entries, page_number)

    for first, second in combinations(descriptions[:8], 2):
        if not _contrasting_labels(first[0], second[0]):
            continue
        yield _candidate(f"{first[0]} vs {second[0]}", page_number,
                         columns=[first[1], second[1]],
                         rows=[{"name": "Description", "cells": [first[2], second[2]]}])


def _spaced_comparisons(tables, page_number):
    for table in tables:
        if table.kind == "features":
            entries = [
                (header, {row[0]: row[index] for row in table.rows})
                for index, header in enumerate(table.columns[1:], 1)
            ]
            yield from _pairs("Feature comparison", entries, page_number)
        elif table.kind == "axis":
            for label, left, right in table.rows:
                concepts = [value.split(":", 1) for value in (left, right)]
                if all(len(parts) == 2 and 2 <= len(parts[0]) <= 65 for parts in concepts):
                    yield _candidate(
                        f"{concepts[0][0]} vs {concepts[1][0]}", page_number,
                        columns=[parts[0].strip() for parts in concepts],
                        rows=[{"name": label, "cells": [parts[1].strip() for parts in concepts]}],
                    )
        elif table.kind == "options":
            entries = [(row[0], dict(zip(table.columns[1:], row[1:]))) for row in table.rows[:6]]
            yield from _pairs(table.columns[0], entries, page_number)
        elif table.kind == "pros_cons":
            yield _candidate(
                f"{table.columns[0]} and {table.columns[1]}", page_number, columns=table.columns,
                rows=[{"name": "Considerations", "cells": [
                    "\\n".join(row[col] for row in table.rows) for col in range(2)
                ]}],
            )


def find_comparison_candidates(layout_text, page_number):
    """Find aligned three-column tables and paired 'versus' explanations."""
    lines = (layout_text or "").splitlines()
    if is_non_instructional_page(lines):
        return []
    found = list(_period_comparisons(lines, page_number))
    if _is_question_page(lines):
        return found
    tables = list(spaced_tables(lines))
    found.extend(_spaced_comparisons(tables, page_number))
    lines = without_tables(lines, tables)
    found.extend(_text_comparisons(lines, page_number))
    found.extend(_worked_outcome_comparisons(lines, page_number))
    found.extend(_layout_comparisons(lines, page_number))
    found.extend(_subsection_comparisons(lines, page_number))
    for index in range(len(lines)):
        table = _table_candidate(lines, index, page_number)
        if table:
            found.append(table)
        found.extend(_outcome_comparisons(lines, index, page_number))
        if COMPARISON_HEADING.fullmatch(_clean(lines[index])):
            paired = _paired_comparison(lines, index, page_number)
            if paired:
                found.append(paired)
    unique = []
    seen = set()
    for item in found:
        key = (item["title"].casefold(), tuple(name.casefold() for name in item["columns"]))
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique
