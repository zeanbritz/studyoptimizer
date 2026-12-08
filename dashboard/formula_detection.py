"""Conservative formula suggestions from selectable PDF text.

The editable structure preserves multi-word quantities and mathematical symbols.
"""

import re
import unicodedata
from uuid import uuid4

from .pdf_text import (
    NUMBERED_HEADING, VERBAL_GLOSS, bullet_text, clean, exercise_context,
    is_non_instructional_page, short_heading, taught_heading,
)


COMMA_LINKED_VARIABLE = r"[^\W\d][\w]*(?:\s*,\s*[^\W\d][\w]*)+"
TOKEN = re.compile(
    rf"\d+(?:\.\d+)?|{COMMA_LINKED_VARIABLE}|[^\W\d][\w]*|[=+\-*/^()|<>{{}}\[\]$%~≠]",
    re.UNICODE,
)
PASTE_TOKEN = re.compile(
    rf"\d+(?:\.\d+)?|{COMMA_LINKED_VARIABLE}|[^\W\d][\w]*|[=+\-*/^()|<>{{}}\[\]$%~≠]",
    re.UNICODE,
)
FUNCTIONS = {"exp", "ln", "log", "sin", "cos", "tan", "sqrt"}
HEADING = re.compile(r"^[A-Z][A-Z ]{2,39}$")
PROSE_MARKER = re.compile(r"\b(?:where|because|which|when|therefore|is|are)\b", re.I)
SPACED_FUNCTION_LHS = re.compile(r"^%?[^\W\d][\w]*\([^()]*\)$", re.UNICODE)
# A quantity name such as "Expected Equity Return" must stay one editor part.
QUANTITY = re.compile(
    r"(?:[^\W\d]\w*(?:-[^\W\d]\w*)*|[A-Z]+/[A-Z]+)"
    r"(?:\s+(?:[^\W\d]\w*(?:-[^\W\d]\w*)*|[A-Z]+/[A-Z]+)){1,7}$"
)
QUANTITY_CONNECTORS = {"in", "of", "per", "to", "for", "on", "and"}
QUANTITY_STOP_WORDS = {
    "a", "an", "the", "has", "have", "had", "will", "should", "was", "were",
    "includes", "depends", "relies", "therefore", "since", "based", "please", "using", "we", "you",
}
NAMED_OR_MATH_TERM = r"[\w/ ]{2,50}"
VERBAL_EQUALITY = re.compile(
    rf"^({NAMED_OR_MATH_TERM}?)\s+must equal\s+({NAMED_OR_MATH_TERM})[.]?$",
    re.I,
)
NUMERIC_WORKING = re.compile(r"^[\d\s.%$+*/()\-]+$")
SUPERSCRIPT_CHARACTERS = str.maketrans({
    "⁰": "^0", "¹": "^1", "²": "^2", "³": "^3", "⁴": "^4",
    "⁵": "^5", "⁶": "^6", "⁷": "^7", "⁸": "^8", "⁹": "^9",
    "⁺": "^+", "⁻": "^-",
})


MATH_ROW = re.compile(r"^\s*(?P<left>[^=]+)=\s*(?P<top>[^=]+?)(?:\s*=\s*[^=]+)*\s*$")
INLINE_PRODUCT = re.compile(
    r"\b(?:using|use)\s+(?:the|this)\s+formula\s+(?P<left>[^\W\d]\w{2,})\s*="
    r"\s*(?P<first>[^\W\d])\s{2,}(?P<second>[^\W\d])\s{2,}"
    r"(?P<top>[^\W\d]\w*)\s{2,}(?:we|to)\s", re.I,
)
RELATIVE_INPUT = re.compile(
    r"^(?P<label>(?:current|initial|previous|old|expected|ending|new|final)\s+[^=;]{1,42})"
    r"\s*=\s*(?P<value>\d+(?:\.\d+)?%?)$", re.I,
)
NAMES_WITH_UNIT = re.compile(r"\s*\(%\)(?=\s*(?:=|\+|$))")


def _inline_product_fraction(raw, below):
    """Read an inline math product whose indices and denominator share a lower row."""
    product = INLINE_PRODUCT.search(raw)
    if not product:
        return ""
    tokens = list(re.finditer(r"\S+", below))
    if len(tokens) != 4 or raw.index("=") <= tokens[0].start():
        return ""
    if any(
        not re.fullmatch(r"[^\W\d]\w*(?:,[^\W\d]\w*)?", token.group())
        for token in tokens
    ) or any(
        abs(product.start(name) - token.start()) > 4
        for name, token in zip(("first", "second", "top"), tokens[1:])
    ):
        return ""
    label = product["left"]
    if not label[-1].isupper():
        return ""
    index, first_index, second_index, bottom = (token.group() for token in tokens)
    return (
        f"{label[:-1]}_{index}^{label[-1]} = {product['first']}_{first_index} * "
        f"{product['second']}_{second_index} * ({product['top']} / {bottom})"
    )


def _stacked_fraction(raw, below):
    match = MATH_ROW.fullmatch(raw)
    if not match or ";" in raw:
        return ""
    left = clean(match["left"])
    if left[0:1].isdigit() or ":" in left:
        return ""
    indexed = re.fullmatch(r"\s+([a-z])\s{2,}(\d+(?:\.\d+)?)\s*", below)
    if indexed and indexed.start(1) < raw.index("=") and re.search(r"\w\s*\)$", left):
        # In E(R_p), a typeset index can sit on the same extraction row as
        # the denominator. It belongs to the left-hand side.
        left = f"{left[:-1].rstrip()}_{indexed[1]})"
        below = " " * indexed.start(2) + indexed[2]
    denominator = clean(below)
    # The denominator must sit below the numerator, away from the page's
    # text margin. An ordinary next paragraph must not become a divisor.
    if (
        not denominator or any(char in denominator for char in "=;:")
        or len(denominator) > 70
    ):
        return ""
    first = len(below) - len(below.lstrip())
    top = clean(match["top"])
    top_start = raw.index("=") + 1
    top_start += len(raw[top_start:]) - len(raw[top_start:].lstrip())
    top_end = match.end("top")
    bottom_center = first + len(below.rstrip().lstrip()) / 2
    top_center = (top_start + top_end) / 2
    if (
        first < max(3, top_start - 1) or first + len(below.strip()) > top_end + 2
        or abs(top_center - bottom_center) > max(2, (top_end - top_start) * 0.24)
    ):
        return ""
    if not (NUMERIC_WORKING.fullmatch(_normalise_equation(denominator)) or _is_quantity(denominator)
            or re.fullmatch(r"[^\W\d]\w{0,15}", denominator)):
        return ""
    return f"{left} = ({top}) / ({denominator})"


def _relative_change(equation, recent_lines):
    """Generalise a displayed relative change when its two inputs were named."""
    match = re.fullmatch(
        r"([^=]+)=\s*\((\d+(?:\.\d+)?%?)\s*-\s*(\d+(?:\.\d+)?%?)\)\s*/\s*\((\d+(?:\.\d+)?%?)\)",
        _normalise_equation(equation),
    )
    if not match or match[3] != match[4] or match[2] == match[3]:
        return ""
    values = {}
    for line in recent_lines:
        for part in clean(line).split(";"):
            if reading := RELATIVE_INPUT.fullmatch(part.strip()):
                values.setdefault(reading["value"], set()).add(reading["label"].strip())
    if any(len(values.get(number, ())) != 1 for number in (match[2], match[3])):
        return ""
    new, old = (next(iter(values[number])) for number in (match[2], match[3]))
    label = match[1].strip()
    if label.count("(") == label.count(")") + 1:
        label += ")"
    return f"{label} = ({new} - {old}) / {old}"


def _join_wrapped_equation(raw, below):
    """Reconnect a formula broken at the right margin before parsing it."""
    line, continuation = clean(raw), clean(below)
    if (
        len(line) < 65 or line.count("=") != 1 or "=" in continuation
        or len(raw) - len(raw.lstrip()) != len(below) - len(below.lstrip())
        or not re.match(r"^(?:[a-z]|[+−–*/×÷)])", continuation)
    ):
        return None
    unclosed = any(line.count(left) > line.count(right) for left, right in ("()", "[]", "{}"))
    named_denominator = "/" in line and re.fullmatch(
        r"(?:after|before|per|at|during)\s+[\w -]{2,30}", continuation, re.I,
    )
    if not (unclosed or named_denominator):
        return None
    joined = f"{line} {continuation}"
    try:
        equation_to_structure(joined)
    except ValueError:
        return None
    return joined


def layout_equations(page_text):
    """Return editable candidates and a copy of the layout with recognised fractions joined."""
    lines = (page_text or "").splitlines()
    output = list(lines)
    additional = {}
    for index, raw in enumerate(lines[:-1]):
        below = lines[index + 1]
        if "=" not in raw or not below.strip():
            continue
        joined = _join_wrapped_equation(raw, below) or _inline_product_fraction(raw, below) or _stacked_fraction(raw, below)
        if not joined:
            continue
        output[index] = additional[index] = _relative_change(joined, lines[max(0, index - 5):index]) or joined
        output[index + 1] = ""
    return output, additional


def _normalise_equation(equation):
    return unicodedata.normalize("NFKC", (
        equation.replace("−", "-").replace("–", "-")
        .replace("×", "*").replace("÷", "/").strip()
        .translate(SUPERSCRIPT_CHARACTERS)
    ))


def _formula_element(value):
    value = re.sub(r"\s*,\s*", ",", value)
    if value in {"=", "+", "-", "*", "/", "^", "<", ">"}:
        kind = "operator"
    elif re.fullmatch(r"\d+(?:\.\d+)?", value):
        kind = "number"
    elif value in {"(", ")", "{", "}", "[", "]", "|", "$", "%", "~", "≠"} or value.casefold() in FUNCTIONS:
        kind = "symbol"
    else:
        kind = "variable"
    return {
        "id": uuid4().hex,
        "type": kind,
        "value": value,
        "meaning": "",
    }


def _is_quantity(text):
    words = text.casefold().split()
    return bool(
        len(text) <= 50 and QUANTITY.fullmatch(text) and any(len(word) > 1 for word in words)
        and not QUANTITY_STOP_WORDS.intersection(words)
        and words[0] not in QUANTITY_CONNECTORS and words[-1] not in QUANTITY_CONNECTORS
        and not PROSE_MARKER.search(text)
    )


def _equation_tokens(part):
    tokens = []
    # Leave compact letter/letter notation intact inside named quantities.
    part = re.sub(r"(?<=[A-Za-z]{2})-(?=[A-Za-z]{2})", "\u2011", part)
    for fragment in re.split(r"([+\-*^()|<>{}\[\]$%~≠]|(?<![A-Z])\/|\/(?![A-Z]))", part):
        fragment = fragment.replace("\u2011", "-")
        fragment = " ".join(fragment.split())
        if not fragment:
            continue
        if _is_quantity(fragment):
            tokens.append(fragment)
            continue
        matches = TOKEN.findall(fragment)
        if (
            "".join(re.sub(r"\s*,\s*", ",", value) for value in matches)
            != re.sub(r"\s+", "", fragment)
            or (
                re.search(r"[^\W\d]\s+[^\W\d]", fragment)
                and not all(re.fullmatch(r"[^\W\d]\d*", value) for value in matches)
            )
        ):
            raise ValueError("This equation has symbols the formula editor cannot parse safely.")
        tokens.extend(matches)
    return tokens


def equation_to_structure(equation):
    """Return safe formula-editor tokens, or raise ValueError if ambiguous."""
    equation = _normalise_equation(equation)
    if len(equation) > 200 or equation.count("=") != 1:
        raise ValueError("This equation needs manual entry in the formula editor.")
    lhs, rhs = (part.strip() for part in equation.split("=", 1))
    compact_lhs = re.sub(r"\s+", "", lhs)
    named_lhs = _is_quantity(lhs)
    if (
        not lhs or not rhs
        or not any(char.isalpha() for char in lhs + rhs)
        or (not named_lhs and len(compact_lhs) > 24)
        or (re.search(r"\s", lhs) and not named_lhs and not SPACED_FUNCTION_LHS.fullmatch(compact_lhs))
        or PROSE_MARKER.search(lhs + " " + rhs)
    ):
        raise ValueError("This equation needs manual entry in the formula editor.")
    tokens = [*_equation_tokens(lhs), "=", *_equation_tokens(rhs)]
    bracket_pairs = {")": "(", "]": "[", "}": "{"}
    brackets = []
    for token in tokens:
        if token in bracket_pairs.values():
            brackets.append(token)
        elif token in bracket_pairs and (not brackets or brackets.pop() != bracket_pairs[token]):
            raise ValueError("This equation has incomplete brackets.")
    if brackets or len(tokens) > 40 or any(len(value) > 50 for value in tokens):
        raise ValueError("This equation needs manual entry in the formula editor.")
    return [_formula_element(value) for value in tokens]


def pasted_equation_to_structure(equation):
    """Keep recognised parts of a pasted equation instead of rejecting all of it."""
    source = _normalise_equation(equation)
    partial = False

    if len(source) > 400:
        source = source[:400]
        partial = True

    # Explanatory text often follows an otherwise usable equation. Stop before
    # it so normal words do not become pretend variables in the builder.
    prose = PROSE_MARKER.search(source)
    if prose:
        source = source[:prose.start()].rstrip()
        partial = True

    first_equals = source.find("=")
    if first_equals >= 0:
        second_equals = source.find("=", first_equals + 1)
        if second_equals >= 0:
            source = source[:second_equals].rstrip()
            partial = True

    tokens = []
    last_end = 0
    for match in PASTE_TOKEN.finditer(source):
        if source[last_end:match.start()].strip():
            partial = True
        tokens.append(match.group())
        last_end = match.end()
        if len(tokens) >= 40:
            partial = True
            break
    if source[last_end:].strip():
        partial = True

    structure = [_formula_element(value) for value in tokens]
    count = len(structure)
    if not count:
        message = "No recognised formula parts were added. You can still build it manually."
    elif partial:
        message = (
            f"Added {count} recognised formula part{'s' if count != 1 else ''}; "
            "skipped the parts the builder cannot use."
        )
    else:
        message = f"Added {count} formula part{'s' if count != 1 else ''} to the builder."

    return {"structure": structure, "message": message, "partial": partial}


def _worked_mean(equation, heading):
    if not re.search(r"\b(?:equal[ -]weighted|average)\b", heading, re.I):
        return ""
    match = re.fullmatch(r"[^=]+=\s*\(([\d.+\s%]+)\)\s*/\s*\((\d+)\)", equation)
    if not match:
        return ""
    values = [value.strip() for value in match[1].split("+")]
    if len(values) < 2 or len(values) != int(match[2]):
        return ""
    if re.search(r"\brisk premiums?\b", heading, re.I):
        return "Mean Risk Premium = Sum of Risk Premiums / Number of Investments"
    if re.search(r"\breturns?\b", heading, re.I):
        return "Equal-Weighted Portfolio Return = Sum of Asset Returns / Number of Investments"
    return ""


LEGEND_ENTRY = re.compile(r"^([^\W\d]\w{0,15})\s*=\s*([A-Za-z][^=]{3,90})$")
UNIT_FACTOR = re.compile(r"^([^\W\d]\w*)\s*=\s*([^\W\d]\w*)\s+1\s*-\s*([^\W\d]\w*)$")


def _formula_legends(lines):
    """Associate a printed 'Where:' symbol legend with its preceding equation."""
    legends, entries = {}, set()
    for index, raw in enumerate(lines):
        if clean(raw).casefold() not in {"where:", "where"}:
            continue
        anchor = next((j for j in range(index - 1, max(-1, index - 5), -1) if lines[j].strip()), None)
        if anchor is None or "=" not in lines[anchor]:
            continue
        meanings = {}
        for j in range(index + 1, min(index + 13, len(lines))):
            line = clean(lines[j])
            if not line and not meanings:
                continue
            entry = LEGEND_ENTRY.fullmatch(_normalise_equation(bullet_text(line) or line))
            if not entry:
                break
            meanings[entry[1]] = entry[2].rstrip(".")
            entries.add(j)
        if meanings:
            legends[anchor] = meanings
    return legends, entries


def _restore_complement_factor(equation, meanings, percentage_inputs):
    """Restore a missing product group when paired labels explain the adjustment."""
    match = UNIT_FACTOR.fullmatch(_normalise_equation(equation))
    if not match:
        return equation
    result, base, rate = match.groups()
    before = re.fullmatch(r"(?:pre|before)[ -](\w+) (.+)", meanings.get(base, ""), re.I)
    after = re.fullmatch(r"(?:post|after)[ -](\w+) (.+)", meanings.get(result, ""), re.I)
    if not before or not after or before[1].casefold() != after[1].casefold():
        return equation
    shorter, longer = sorted((before[2].casefold().split(), after[2].casefold().split()), key=len)
    if longer[-len(shorter):] != shorter:
        return equation
    adjustment = after[1].casefold()
    named_rate = meanings.get(rate, "")
    documented_rate = (
        re.search(rf"\b{re.escape(adjustment)}\b", named_rate, re.I)
        and re.search(r"\b(?:rate|percentage|fraction|factor|coefficient|proportion|ratio)\b", named_rate, re.I)
    )
    if documented_rate or (
        not named_rate and rate.casefold() == adjustment[0] and adjustment in percentage_inputs
    ):
        return f"{result} = {base} * (1 - {rate})"
    return equation


def find_formula_candidates(page_text, page_number):
    """Find editable formula suggestions; never write to the database."""
    lines, restored = layout_equations(page_text)
    if is_non_instructional_page(lines):
        return []
    candidates = []
    legends, legend_entries = _formula_legends(lines)
    percentage_inputs = {
        word.casefold()
        for raw in lines
        if (match := re.fullmatch(r"([^=]{1,90})=\s*\d+(?:\.\d+)?\s*%", clean(raw)))
        for word in re.findall(r"[A-Za-z]+", match[1])
    }
    _, solution = exercise_context(lines)
    heading = None
    local_heading = ""
    previous = ""
    step_title = ""
    example_inputs = False
    for index, raw_line in enumerate(lines):
        line = clean(raw_line)
        line = NAMES_WITH_UNIT.sub("", line)
        if not line or index in legend_entries:
            continue
        context, previous = previous, line
        if re.fullmatch(r"(?:worked )?example(?:\s+\d+)?\s*:?", line, re.I):
            example_inputs = True
        elif example_inputs and "=" not in line and re.search(r"[:.!?]$", line) is None and short_heading(line):
            example_inputs = False
        if solution and index in restored:
            line = _worked_mean(line, context) or line
        if HEADING.fullmatch(line):
            heading = line.title()
            continue
        step = re.fullmatch(r"Step\s+\d+\s*[:.)-]?\s+(.+)", line, re.I)
        if step:
            step_title = step.group(1)
            continue
        bullet = bullet_text(line)
        line = bullet or line
        if VERBAL_GLOSS.fullmatch(line):
            continue
        meanings = legends.get(index, {})
        if meanings:
            line = _restore_complement_factor(line, meanings, percentage_inputs)
        if "=" not in line and (label := NUMBERED_HEADING.fullmatch(context)):
            terms = re.split(r"\s+[+−–*/-]\s+", line)
            if len(terms) >= 2 and all(_is_quantity(term.strip()) for term in terms):
                line = f"{label[1]} = {line}"
        if "=" not in line and (topic := taught_heading(line)):
            if len(topic.split()) > 1 and not re.match(
                r"^(?:for |using |expected .+ is expressed as|therefore|since )", topic, re.I,
            ):
                local_heading = topic
        if line.casefold().endswith(" equals:"):
            following = clean(lines[index + 1]) if index + 1 < len(lines) else ""
            if _is_quantity(following):
                line = f"{line[:-8]} = {following}"
        equality = VERBAL_EQUALITY.fullmatch(line)
        if equality:
            line = f"{equality.group(1)} = {equality.group(2)}"
        segments = [part.strip().rstrip(".") for part in line.split(";")]
        equations = []
        ambiguous_group = False
        for segment in segments:
            parts = [part.strip() for part in _normalise_equation(segment).split("=")]
            if len(parts) > 2 and all(NUMERIC_WORKING.fullmatch(part) for part in parts[2:]):
                segment = f"{parts[0]} = {parts[1]}"
            is_named_percentage = len(parts) > 1 and "%" in parts[1] and (
                example_inputs or not (
                    re.search(r"\bconstant\b", context, re.I)
                    or (not bullet and re.fullmatch(r"[^\W\d]\d*(?:_\w+)?", parts[0]))
                )
            )
            if (parts[0] != "0" and NUMERIC_WORKING.fullmatch(parts[0])) or (
                len(parts) > 1 and NUMERIC_WORKING.fullmatch(parts[1])
                and (
                    solution or is_named_percentage
                    or len(parts[0].split()) > 1 or re.search(r"[%/()]", parts[0])
                    or re.search(r"\d\s*[-+*/]\s*\d", parts[1])
                )
            ):
                continue
            try:
                structure = equation_to_structure(segment)
            except ValueError:
                # A mixed worked-solution sentence is not a formula list.
                if len(segments) > 1:
                    ambiguous_group = True
                continue
            equations.append((segment, structure))
        if ambiguous_group or len(segments) > 1 and len(equations) != len(segments):
            continue
        for equation, structure in equations:
            lhs = equation.split("=", 1)[0].strip()
            title = f"{heading} ({lhs})" if heading else f"{lhs} equation"
            if meaning := meanings.get(_normalise_equation(lhs)):
                title = meaning[:1].upper() + meaning[1:]
                if short_heading(context) and not context.endswith(":"):
                    heading_words = set(context.casefold().replace("-", " ").split())
                    meaning_words = set(meaning.casefold().replace("-", " ").split())
                    if len(heading_words & meaning_words) >= 2:
                        title = context
            elif lhs.casefold() == "expected return" and (scope := re.match(r"^for ([^,]{3,45}), (?:a |the )?model\b", context, re.I)):
                title = f"{scope[1].capitalize()} {lhs.lower()}"
            elif index in restored and step_title:
                title = step_title
            elif lhs.casefold() in {"expected return", "e(r)"} and local_heading:
                title = f"{local_heading} ({lhs})"
            if step_title and re.search(r"\bexcluding\b", step_title, re.I):
                title = step_title
            candidates.append({
                "title": title[:255],
                "equation": equation,
                "structure": structure,
                "page": page_number,
                "confidence": "strong" if heading else "possible",
            })
    return candidates
