import hashlib
import re
from collections import Counter
from dataclasses import dataclass, field

from a11y_pipeline.adapters.docx.parser import CAPTION
from a11y_pipeline.adapters.markdown.parser import (
    MAX_CANDIDATES,
    WORD,
    _Builder,
    _finish,
    _maths_accessibility,
)
from a11y_pipeline.ir.ids import container_id
from a11y_pipeline.ir.models import Accessibility, Container, DocumentIR, Issue

# A plain text file read into the document model. Plain text has no markup, so its structure is
# read from the conventions people type: a line underlined with "=" or "-" is a heading, "-",
# "*", "•" or "1." start list items, columns lined up with spaces are a table, lines wrapped at
# a fixed width are one paragraph, and short lines on their own may be headings, which the
# outline step decides. Every letter and digit of the file is accounted for afterwards, so
# nothing is lost in the reading.

TAB_WIDTH = 8
# A line of one repeated symbol: a rule between parts, or the underline of a heading
RULE = re.compile(r"^\s*([-=_*~#+.^•·─━═])(?:\s*\1){2,}\s*$")
UNDERLINE = re.compile(r"^\s*([=\-~^*#+_.─━═])\1{2,}\s*$")
# Underline characters in the order their heading levels usually go
UNDERLINE_LEVELS = {"=": 1, "═": 1, "━": 1, "#": 1, "*": 1, "-": 2, "─": 2, "~": 3, "^": 3, "+": 3}
ATX = re.compile(r"^ {0,3}(#{1,6})\s+(\S.*?)(?:\s+#+)?\s*$")
BULLET = re.compile(r"^(\s*)([-*+•◦▪▫‣⁃●○■□–·]|o)\s+(?=\S)")
NUMBER = re.compile(r"^(\s*)(?:(\d{1,3})[.)]|\((\d{1,3})\))\s+(?=\S)")
LETTER = re.compile(
    r"^(\s*)(?:([a-zA-Z]|[ivx]{1,5}|[IVX]{1,5})[.)]|\(([a-zA-Z]|[ivx]{1,5})\))\s+(?=\S)"
)
SECTION_NUMBER = re.compile(r"^(\d{1,2}(?:\.\d{1,2})+)\.?\s+\S")
NUMBERED_ITEM = re.compile(
    r"^(?:Q|Question|Problem|Exercise|Task|Step|Activity|Example)\s*#?\d+\b", re.IGNORECASE
)
PART_WORD = re.compile(
    r"^(?:Chapter|Lecture|Week|Module|Unit|Section|Part|Lesson|Day|Topic|Appendix|Lab)\s+"
    r"[\dIVXivx]+\b"
)
QUOTE = re.compile(r"^\s*>\s?")
FENCE = re.compile(r"^\s*(```|~~~)")
BOX_DRAWING = re.compile(r"[\u2500-\u259f]")
# A ruler of dash runs under a table's header, one run for each column
RULER = re.compile(r"^\s*-{2,}(?:\s+-{2,})+\s*$")
TEX_COMMAND = re.compile(r"\\[A-Za-z]{2,}")
# Mathematical letters and operators, as text copied from typeset maths has
UNICODE_MATHS = re.compile(r"[\u2200-\u22ff\U0001d400-\U0001d7ff\u2032-\u2037]")
# A line or box edge: three or more of the same symbol in a row
EDGE = re.compile(r"([-=_~*#.+])\1{2,}")
# Symbols ASCII drawings are made of
ART = set("|/\\_+-=*<>^#~.:()[]{}'`")
CODE_LINE = re.compile(
    r"(;\s*$|\{\s*$|^\s*\}|^\s*(?:def|class|return|import|from|#include|for|while|if|elif|else"
    r"|print|function|var|let|const|public|private|static|int|void|using|package)\b"
    r"|^\s*[A-Za-z_][\w.]*\([^)]*\)\s*$|^\s*(?:>>>|\$)\s)"
)
# "$...$" holding TeX, as notes written by people who write LaTeX have it, and "$$...$$" in
# the middle of a sentence
INLINE_TEX = re.compile(r"(?<![\\$\w])\$(?=\S)([^$\n]*?[\\^_{}][^$\n]*?)(?<=\S)\$(?![\w$])")
# Maths holds a symbol; "$$ but $$" between two equations wrapped over lines does not
INLINE_DISPLAY = re.compile(r"(?<![\\$])\$\$(?=[^$\n]*[\\^_{}=+<>|0-9])([^$\n]+?)\$\$(?!\$)")
SENTENCE_ENDS = (".", ",", ";", "!", ")")
ABBREVIATIONS = {
    "vs", "etc", "eg", "ie", "dr", "mr", "mrs", "ms", "prof", "st", "no", "fig", "eq", "cf",
    "al", "approx", "dept", "inc", "ltd", "jr", "sr", "e", "i", "g",
}  # fmt: skip
URL = re.compile(r"\b(?:https?://|www\.)\S+", re.IGNORECASE)
ALNUM = re.compile(r"[^\W_]", re.UNICODE)
# A wrapped paragraph's lines fill most of the width it was wrapped at
WRAP_SHARE = 0.85
MAX_HEADING_WORDS = 12


@dataclass
class Line:
    number: int
    text: str
    indent: int
    # A form feed starts a new page, as text saved from a PDF has between pages
    page_break: bool = False
    # The line before its tabs were expanded, for a table typed with tabs
    raw: str = ""

    @property
    def body(self) -> str:
        return self.text.strip()


@dataclass
class _Reading:
    builder: _Builder
    width: int | None
    base_indent: int
    dropped: list[str] = field(default_factory=list)
    underline_order: list[str] = field(default_factory=list)
    list_id: str | None = None
    list_kind: str | None = None
    list_indents: list[int] = field(default_factory=list)
    numbers: dict[tuple[str, int], list[int]] = field(default_factory=dict)


def parse_text(source: str, main_file: str) -> DocumentIR:
    # The document model of one plain text file, read line by line into blocks
    raw_lines = source.split("\n")
    lines = [_line(number, text) for number, text in enumerate(raw_lines)]
    builder = _Builder(main_file, raw_lines)
    reading = _Reading(builder, _wrap_width(lines), _base_indent(lines))
    for block in _blocks(lines):
        _read_block(block, reading)
    _numbering(reading)
    if not builder.containers:
        builder.container()
    metadata: dict[str, str] = {}
    _finish(builder, metadata)
    _plain_text_features(builder, reading)
    _strongest_candidates(builder)
    issues = list(builder.issues)
    if not _accounted_for(source, builder, reading):
        # The reading lost or reordered text: every block is kept as lines of a paragraph
        return _plain_reading(source, main_file)
    return DocumentIR(
        document_id=hashlib.sha256(source.encode("utf-8")).hexdigest()[:16],
        source_format="text",
        main_file=main_file,
        metadata=metadata,
        containers=builder.containers,
        elements=builder.elements,
        issues=issues,
    )


def _line(number: int, text: str) -> Line:
    page_break = "\f" in text
    raw = text.replace("\f", "").rstrip()
    text = raw.expandtabs(TAB_WIDTH)
    return Line(number, text, len(text) - len(text.lstrip()), page_break, raw)


def _blocks(lines: list[Line]) -> list[list[Line]]:
    # Runs of lines between blank lines; a fenced or display maths block stays whole
    blocks: list[list[Line]] = []
    current: list[Line] = []
    fence: str | None = None
    maths = False
    for line in lines:
        body = line.body
        if fence is not None:
            current.append(line)
            if body.startswith(fence):
                fence = None
                blocks.append(current)
                current = []
            continue
        if maths:
            current.append(line)
            if body.count("$$") % 2 == 1 or body.endswith("\\]"):
                maths = False
                blocks.append(current)
                current = []
            continue
        match = FENCE.match(line.text)
        if match:
            if current:
                blocks.append(current)
            current, fence = [line], match.group(1)
            continue
        # Display maths opens on a line that leaves "$$" or "\\[" open, at the start of a block;
        # inside a paragraph, a wrapped line starting with "$$" carries on the sentence
        opens = body.startswith("$$") and body.count("$$") % 2 == 1
        opens = opens or (body.startswith("\\[") and "\\]" not in body)
        if body in {"$$", "\\["} or (opens and not current):
            if current:
                blocks.append(current)
            current, maths = [line], True
            continue
        if not body or line.page_break:
            if current:
                blocks.append(current)
            current = []
            if not body:
                continue
        current.append(line)
    if current:
        blocks.append(current)
    return blocks


def _wrap_width(lines: list[Line]) -> int | None:
    # The width a file's paragraphs were wrapped at, or None when each paragraph is one line
    # and every line break was typed on purpose
    wrapped = [
        len(line.text)
        for line, after in zip(lines, lines[1:], strict=False)
        if line.body and after.body and len(line.text) >= 40 and _prose(line.body)
    ]
    if len(wrapped) < 5:
        return None
    wrapped.sort()
    width = wrapped[int(0.9 * (len(wrapped) - 1))]
    near = sum(width - 20 <= length <= width + 2 for length in wrapped)
    return width if near >= 0.6 * len(wrapped) and width <= 160 else None


def _base_indent(lines: list[Line]) -> int:
    indents = Counter(line.indent for line in lines if line.body)
    return indents.most_common(1)[0][0] if indents else 0


def _prose(text: str) -> bool:
    letters = sum(ch.isalpha() for ch in text)
    return letters >= 0.6 * len(text.replace(" ", ""))


def _read_block(block: list[Line], reading: _Reading) -> None:
    first = block[0].body
    if FENCE.match(block[0].text):
        closed = len(block) > 1 and FENCE.match(block[-1].text) is not None
        _code(block[1:-1] if closed else block[1:], block, reading)
        fences = {block[0].number: block[0], block[-1].number: block[-1]}.values()
        reading.dropped.extend(line.body for line in fences if FENCE.match(line.text))
        _end_list(reading)
        return
    if first.startswith(("$$", "\\[")):
        _display_maths(block, reading)
        return
    if len(block) == 1 and RULE.match(block[0].text):
        reading.dropped.append(first)
        _end_list(reading)
        return
    heading = _underlined(block)
    if heading is not None:
        count, text_line, char = heading
        _heading(text_line, block[:count], _underline_level(char, reading), reading, "underline")
        reading.dropped.extend(line.body for line in block[:count] if line is not text_line)
        if block[count:]:
            _read_block(block[count:], reading)
        return
    atx = ATX.match(block[0].text)
    if atx and len(block) == 1:
        reading.dropped.append(first.replace(atx.group(2), "", 1))
        _heading_text(atx.group(2), block[:1], len(atx.group(1)), reading, "hashes")
        return
    if all(QUOTE.match(line.text) for line in block):
        _quote(block, reading)
        return
    rows = _table(block)
    if rows is not None:
        _end_list(reading)
        _add_table(block, rows, reading)
        return
    if _is_bare_tex(block):
        _end_list(reading)
        _bare_tex(block, reading)
        return
    if _is_drawing(block):
        _end_list(reading)
        _drawing(block, reading)
        return
    if _is_code(block, reading):
        _end_list(reading)
        _code(block, block, reading)
        return
    if _list_start(block[0].text, block) is not None:
        _list(block, reading)
        return
    # A line that leads into a list or a table directly below it is read on its own
    if len(block) >= 3 and _table(block[1:]) is not None:
        _read_block(block[:1], reading)
        _read_block(block[1:], reading)
        return
    for index in range(1, len(block)):
        if _list_start(block[index].text, block[index:]) is not None:
            _read_block(block[:index], reading)
            _read_block(block[index:], reading)
            return
    _end_list(reading)
    _prose_block(block, reading)


def _underlined(block: list[Line]) -> tuple[int, Line, str] | None:
    # A heading over a line of "=" or "-" as long as it, with an optional line above too
    if len(block) >= 3 and UNDERLINE.match(block[0].text) and UNDERLINE.match(block[2].text):
        if _underline_fits(block[1], block[2]) and WORD.search(block[1].body):
            return 3, block[1], UNDERLINE.match(block[2].text).group(1)  # type: ignore[union-attr]
    if len(block) >= 2 and UNDERLINE.match(block[1].text) and not UNDERLINE.match(block[0].text):
        if _underline_fits(block[0], block[1]) and WORD.search(block[0].body):
            return 2, block[0], UNDERLINE.match(block[1].text).group(1)  # type: ignore[union-attr]
    return None


def _underline_fits(text: Line, underline: Line) -> bool:
    return len(underline.body) >= max(3, 0.5 * len(text.body)) and len(text.body.split()) <= 15


def _underline_level(char: str, reading: _Reading) -> int:
    # The first kind of underline in a file is its top level, as reStructuredText reads them;
    # a file that starts with "-" headings still has "=" above them when it uses both
    if char not in reading.underline_order:
        reading.underline_order.append(char)
    order = sorted(reading.underline_order, key=lambda c: UNDERLINE_LEVELS.get(c, 4))
    return min(order.index(char) + 1, 6)


def _heading(text_line: Line, lines: list[Line], level: int, reading: _Reading, how: str) -> None:
    _heading_text(text_line.body, lines, level, reading, how)


def _heading_text(text: str, lines: list[Line], level: int, reading: _Reading, how: str) -> None:
    _end_list(reading)
    builder = reading.builder
    if (builder.headings or builder.elements) and level <= 2:
        builder.containers.append(
            Container(id=container_id(len(builder.containers) + 1), kind="section")
        )
    element = builder.add(
        "heading",
        text,
        _span(lines),
        "text_heading",
        attrs={"level": level, "marked_by": how},
        accessibility=Accessibility(role=f"H{level}"),
    )
    if level <= 2 and builder.container().title_element_id is None:
        builder.container().title_element_id = element.id
    builder.headings.append(element.id)


def _quote(block: list[Line], reading: _Reading) -> None:
    _end_list(reading)
    bodies = []
    for line in block:
        marker = QUOTE.match(line.text)
        reading.dropped.append(marker.group(0) if marker else "")
        bodies.append(line.text[marker.end() :].strip() if marker else line.body)
    reading.builder.add(
        "paragraph",
        " ".join(body for body in bodies if body),
        _span(block),
        "text_quote",
        attrs={"source_lines": bodies, "quote": True},
    )


def _display_maths(block: list[Line], reading: _Reading) -> None:
    _end_list(reading)
    text = "\n".join(line.text for line in block).strip()
    for opening, closing in (("$$", "$$"), ("\\[", "\\]")):
        if text.startswith(opening) and text.endswith(closing) and len(text) > 4:
            tex = text[len(opening) : -len(closing)].strip()
            if _reads_as_text(tex):
                break
            reading.dropped.extend([opening, closing])
            reading.builder.add(
                "formula",
                tex,
                _span(block),
                "text_maths",
                accessibility=_maths_accessibility(tex),
                content={"text": tex, "tex": tex},
            )
            return
    _prose_block(block, reading)


def _reads_as_text(tex: str) -> bool:
    # What was taken for maths but is sentences or list items: words of the text, not symbols
    if any(_list_start(line, []) or QUOTE.match(line) for line in tex.split("\n")):
        return True
    outside = re.sub(r"\\[A-Za-z]+\*?(\{[^{}]*\})?|\$[^$]*\$", " ", tex)
    words = re.findall(r"\b[A-Za-z]{3,}\b", outside)
    return len(words) >= 6 or "$$" in tex


def _table(block: list[Line]) -> list[list[str]] | None:
    # Rows of cells: between pipes, between tabs, or in columns lined up with spaces
    rows = _pipe_rows(block)
    for reader in (_tab_rows, _ruled_rows, _aligned_rows):
        if rows is None:
            rows = reader(block)
    if rows is None or len(rows) < 2 or len({len(row) for row in rows}) != 1 or len(rows[0]) < 2:
        return None
    words = [len(cell.split()) for row in rows for cell in row]
    if sum(words) / len(words) > 10:
        return None
    # Two columns of bullets side by side are a slide's layout, not a table
    if any(BULLET.match(cell) for row in rows for cell in row):
        return None
    return rows


def _pipe_rows(block: list[Line]) -> list[list[str]] | None:
    # A table's pipes are at its edges or over a border; "a | b" in a command's synopsis is not
    content = [line for line in block if not _border(line.body)]
    if len(content) < 2 or not all("|" in line.body for line in content):
        return None
    edged = all(line.body.startswith("|") or line.body.endswith("|") for line in content)
    if not edged and len(content) == len(block):
        return None
    rows = []
    for line in content:
        body = line.body
        if body.startswith("|"):
            body = body[1:]
        if body.endswith("|"):
            body = body[:-1]
        rows.append([cell.strip() for cell in re.split(r"(?<!\\)\|", body)])
    return rows


def _border(body: str) -> bool:
    # A line between rows: dashes, equals signs, pluses, pipes and colons only
    return bool(body) and set(body) <= set("-=+|: ─━═┼┬┴├┤") and bool(set(body) & set("-=─━═"))


def _tab_rows(block: list[Line]) -> list[list[str]] | None:
    # Cells typed with tabs between them
    if not all("\t" in line.raw.strip() for line in block):
        return None
    return [[cell.strip() for cell in re.split(r"\t+", line.raw.strip())] for line in block]


def _ruled_rows(block: list[Line]) -> list[list[str]] | None:
    # Columns marked by a ruler of dashes under the header, each run of dashes one column, as
    # pandoc and many hand-made tables have them; a cell may be centred or empty
    rulers = [line for line in block if RULER.match(line.text)]
    if not rulers:
        return None
    spans = [(m.start(), m.end()) for m in re.finditer(r"-+", rulers[0].text)]
    if len(spans) < 2:
        return None
    rows = []
    for line in block:
        if RULER.match(line.text):
            continue
        cells = [""] * len(spans)
        for chunk in re.finditer(r"\S+(?: \S+)*", line.text):
            overlaps = [min(chunk.end(), end) - max(chunk.start(), start) for start, end in spans]
            best = max(range(len(spans)), key=lambda index: overlaps[index])
            if overlaps[best] <= 0:
                return None
            cells[best] = f"{cells[best]} {chunk.group(0)}".strip()
        rows.append(cells)
    return rows


def _aligned_rows(block: list[Line]) -> list[list[str]] | None:
    content = [line for line in block if not _border(line.body)]
    if len(content) < 2:
        return None
    starts: list[list[int]] = []
    rows: list[list[str]] = []
    for line in content:
        cells = [(m.start(), m.group(0)) for m in re.finditer(r"\S+(?: \S+)*", line.text)]
        if len(cells) < 2:
            return None
        starts.append([start for start, _ in cells])
        rows.append([cell for _, cell in cells])
    if len({len(row) for row in rows}) != 1:
        return None
    # Every column starts, or ends, at the same place on every row
    for column in range(1, len(rows[0])):
        begins = [row[column] for row in starts]
        ends = [start + len(row[column]) for start, row in zip(begins, rows, strict=True)]
        if max(begins) - min(begins) > 1 and max(ends) - min(ends) > 1:
            return None
    return rows


def _add_table(block: list[Line], rows: list[list[str]], reading: _Reading) -> None:
    for line in block:
        if _border(line.body):
            reading.dropped.append(line.body)
    reading.builder.add(
        "table",
        "\n".join(" | ".join(row) for row in rows),
        _span(block),
        "text_table",
        attrs={"rows": rows, "header_rows": 1, "headers": _headers(block, rows)},
    )


def _headers(block: list[Line], rows: list[list[str]]) -> str:
    # A rule under the first row, or three or more columns, make the first row the header. Two
    # columns are labels and their values, as "Office   HRBB 301", unless the first row names
    # a column of numbers
    if any(_border(line.body) for line in block[1:]) or len(rows[0]) >= 3:
        return "first_row"
    values = [row[1] for row in rows[1:]]
    numbers = sum(bool(re.search(r"\d", value)) for value in values)
    if not re.search(r"\d", rows[0][1]) and numbers >= 0.67 * len(values):
        return "first_row"
    return "first_column"


def _is_drawing(block: list[Line]) -> bool:
    # A picture drawn with symbols: boxes, arrows and lines rather than words. TeX and typeset
    # maths are symbols too, but they are maths
    if len(block) < 2:
        return False
    text = "\n".join(line.body for line in block)
    if TEX_COMMAND.search(text) or "$" in text or UNICODE_MATHS.search(text):
        return False
    if len(BOX_DRAWING.findall(text)) >= 4:
        return True
    drawn = text.replace(" ", "").replace("\n", "")
    symbols = sum(ch in ART for ch in drawn)
    edges = sum(bool(EDGE.search(line.body)) for line in block)
    upright = Counter(column for line in block for column, ch in enumerate(line.text) if ch in "|+")
    columns = sum(count >= 2 for count in upright.values())
    # Lines of symbols alone, such as the branches of a tree drawn with "/" and "\\"
    bare = sum(
        len(line.body.replace(" ", "")) >= 2 and all(ch in ART for ch in line.body.replace(" ", ""))
        for line in block
    )
    marks = edges + bare + min(columns, 1)
    shaped = marks >= 2
    return len(drawn) >= 12 and symbols >= 0.35 * len(drawn) and shaped


def _drawing(block: list[Line], reading: _Reading) -> None:
    indent = min(line.indent for line in block)
    art = "\n".join(line.text[indent:] for line in block)
    builder = reading.builder
    nearby = [text for text in builder.texts[-2:] if text]
    builder.add(
        "figure",
        "",
        _span(block),
        "text_drawing",
        attrs={"art": art, "nearby": nearby, "contains_picture": True},
        accessibility=Accessibility(status="needs_description"),
        subtype="text_drawing",
        content={},
    )


def _is_bare_tex(block: list[Line]) -> bool:
    # Maths typed as TeX on lines of its own, without "$$" around it
    text = "\n".join(line.body for line in block)
    if "$" in text or len(TEX_COMMAND.findall(text)) < 2 or _reads_as_text(text):
        return False
    # "Discrete case \\mathbb{E}[x] = ..." is a sentence with maths in it, not maths
    outside = re.sub(r"\\[A-Za-z]+\*?(\{[^{}]*\})?", " ", text)
    if re.search(r"\b[A-Za-z]{3,}\s+[A-Za-z]{2,}\b", outside):
        return False
    return sum(ch in "\\^_{}=" for ch in text) >= 0.08 * len(text.replace(" ", ""))


def _bare_tex(block: list[Line], reading: _Reading) -> None:
    tex = "\n".join(line.body for line in block)
    reading.builder.add(
        "formula",
        tex,
        _span(block),
        "text_maths",
        accessibility=_maths_accessibility(tex),
        content={"text": tex, "tex": tex},
    )


def _is_code(block: list[Line], reading: _Reading) -> bool:
    if any(_list_start(line.text, block) for line in block[:1]):
        return False
    indented = all(line.indent - reading.base_indent >= 4 for line in block)
    code = sum(bool(CODE_LINE.search(line.text)) for line in block)
    return code >= max(2, 0.6 * len(block)) or (indented and code >= 0.5 * len(block))


def _code(body: list[Line], block: list[Line], reading: _Reading) -> None:
    indent = min((line.indent for line in body if line.body), default=0)
    text = "\n".join(line.text[indent:] for line in body)
    reading.builder.add(
        "paragraph", text, _span(block), "text_code", subtype="code", attrs={"language": ""}
    )


def _list_start(text: str, block: list[Line]) -> tuple[str, int, str, int | None] | None:
    # The kind of marker a line starts with, its indent, the marker, and its number
    match = BULLET.match(text)
    if match:
        marker = match.group(2)
        if marker == "o" and sum(bool(re.match(r"^\s*o\s+\S", line.text)) for line in block) < 2:
            return None
        return "bullet", len(match.group(1)), match.group(0).strip(), None
    match = NUMBER.match(text)
    if match:
        number = int(match.group(2) or match.group(3))
        return "number", len(match.group(1)), match.group(0).strip(), number
    match = LETTER.match(text)
    if match and sum(bool(LETTER.match(line.text)) for line in block) >= 2:
        return "letter", len(match.group(1)), match.group(0).strip(), None
    return None


def _list(block: list[Line], reading: _Reading) -> None:
    # Items start at markers; lines without one carry on the item above them
    builder = reading.builder
    items: list[tuple[tuple[str, int, str, int | None], list[Line]]] = []
    for line in block:
        start = _list_start(line.text, block)
        if start is not None:
            items.append((start, [line]))
        elif items:
            items[-1][1].append(line)
    kind = items[0][0][0]
    if reading.list_id is None or reading.list_kind != kind:
        reading.list_id = f"list-{len(builder.elements)}"
        reading.list_kind = kind
        reading.list_indents = []
    single = len(items) == 1 and len(block) == 1
    for (item_kind, indent, marker, number), item_lines in items:
        if indent not in reading.list_indents:
            reading.list_indents = [i for i in reading.list_indents if i < indent] + [indent]
        level = reading.list_indents.index(indent) + 1
        first = item_lines[0].text.strip()
        # Bullets and numbers become the list's own; letters and roman numerals stay in the
        # words, since a Markdown list cannot show them
        keep_marker = item_kind == "letter"
        text_first = first if keep_marker else first[len(marker) :].strip()
        if not keep_marker:
            reading.dropped.append(marker)
        bodies = [text_first, *(line.body for line in item_lines[1:])]
        attrs: dict = {
            "level": level,
            "list_id": reading.list_id,
            "ordered": item_kind == "number",
            "number": number,
            "source_lines": bodies,
        }
        text = " ".join(bodies)
        # A numbered or lettered line on its own may be a section's heading, as "1. Introduction"
        candidate = single and item_kind != "bullet" and _heading_like(first)
        if candidate:
            attrs["heading_like"] = "plain"
            attrs["marker_text"] = marker
        element = builder.add("list_item", text, _span(item_lines), "text_list_item", attrs=attrs)
        if candidate:
            builder.candidates.append(element.id)
        if number is not None:
            reading.numbers.setdefault((reading.list_id, level), []).append(number)


def _end_list(reading: _Reading) -> None:
    reading.list_id = None
    reading.list_kind = None
    reading.list_indents = []


def _numbering(reading: _Reading) -> None:
    # A numbered list is written as one only when its numbers count up by one; otherwise its
    # numbers stay in its words, so none changes
    for element in reading.builder.elements.values():
        if element.semantic_type != "list_item" or not element.attrs.get("ordered"):
            continue
        numbers = reading.numbers.get((element.attrs["list_id"], element.attrs["level"]), [])
        if numbers != list(range(numbers[0], numbers[0] + len(numbers))):
            element.attrs["ordered"] = False
            element.attrs["keep_number"] = True


def _prose_block(block: list[Line], reading: _Reading) -> None:
    # Lines joined where the file wrapped them, kept apart where they were broken on purpose;
    # a short line on its own may be a heading
    builder = reading.builder
    block = [line for line in block if line.body]
    if not block:
        return
    segments: list[list[Line]] = [[block[0]]]
    width = reading.width or _block_width(block)
    for before, line in zip(block, block[1:], strict=False):
        if _wrapped(before, line, block, width):
            segments[-1].append(line)
        else:
            segments.append([line])
    pending: list[Line] = []

    def flush() -> None:
        if pending:
            bodies = [line.body for line in pending]
            builder.add(
                "paragraph",
                " ".join(bodies),
                _span(pending),
                "text_lines",
                attrs={"source_lines": bodies, "line_breaks": len(pending) > 1},
            )
            pending.clear()

    for segment in segments:
        if len(segment) == 1:
            line = segment[0]
            if _heading_like(line.body):
                flush()
                element = builder.add(
                    "paragraph",
                    line.body,
                    _span(segment),
                    "text_line",
                    attrs={
                        "source_lines": [line.body],
                        "heading_like": "plain",
                        "indent": line.indent,
                        "alone": len(block) == 1,
                    },
                )
                builder.candidates.append(element.id)
            else:
                pending.append(line)
            continue
        flush()
        bodies = [line.body for line in segment]
        builder.add(
            "paragraph",
            " ".join(bodies),
            _span(segment),
            "text_paragraph",
            attrs={"source_lines": bodies},
        )
    flush()


def _block_width(block: list[Line]) -> int | None:
    # In a short file, a paragraph of long lines shows the width it was wrapped at
    long = [len(line.text) for line in block if len(line.text) >= 40 and _prose(line.body)]
    return max(long) if len(long) >= 2 else None


def _carries_on(text: str) -> bool:
    # A line that leaves maths open or ends on an operator carries on below
    dollars = text.replace("\\$", "")
    open_maths = dollars.count("$$") % 2 or dollars.replace("$$", "").count("$") % 2
    return bool(open_maths) or text.rstrip()[-1:] in tuple("=+-*/(,[{\\&")


def _wrapped(before: Line, line: Line, block: list[Line], width: int | None) -> bool:
    # A break where the next word would not have fit on the line is where the file wrapped,
    # and a break inside maths is never one typed on purpose
    if _list_start(line.text, block) is not None:
        return False
    # A sentence carries on into an equation on the next line, and an equation carries on onto
    # a line that starts with "="
    if _carries_on(before.body) or line.body.startswith(("$$", "=", "\\[")):
        return True
    if width is None:
        return False
    first_word = line.body.split()[0]
    return len(before.text) + 1 + len(first_word) > WRAP_SHARE * width


def _heading_like(text: str) -> bool:
    # A short line that names something rather than says something
    words = text.split()
    if not words or len(words) > MAX_HEADING_WORDS or len(text) > 90:
        return False
    if not WORD.search(text) or CAPTION.match(text) or URL.fullmatch(text):
        return False
    # "-A num, --after-context=num" names a command's option, not a part of the text
    if text.startswith("-"):
        return False
    if text.rstrip().endswith(SENTENCE_ENDS) and not SECTION_NUMBER.match(text):
        return False
    # A line that leaves maths open or ends on an operator carries on below
    if _carries_on(text):
        return False
    # Two sentences on a line say something; a heading is one phrase. "vs." and "e.g." do not
    # end a sentence
    for match in re.finditer(r"([A-Za-z]+)[.!?]\s+\S", text):
        if match.group(1).lower() not in ABBREVIATIONS and len(match.group(1)) >= 2:
            return False
    first_letter = next((ch for ch in text if ch.isalpha()), "")
    return first_letter.isupper() or text[0].isdigit()


def _plain_text_features(builder: _Builder, reading: _Reading) -> None:
    # How each line that may be a heading looks in plain text, in place of size and boldness
    for element_id in builder.candidates:
        element = builder.elements[element_id]
        text = str(element.attrs.get("marker_text", "")) + " " + str(element.content["text"])
        text = text.strip()
        features = dict(element.attrs.get("features", {}))
        features.pop("bold", None)
        features["line_on_its_own"] = bool(element.attrs.get("alone", True))
        letters = [ch for ch in text if ch.isalpha()]
        if len(letters) >= 3 and all(ch.isupper() for ch in letters):
            features["capitals"] = True
        long_words = [word for word in text.split() if len(word) >= 4 and word[0].isalpha()]
        if long_words and sum(word[0].isupper() for word in long_words) >= 0.6 * len(long_words):
            features["title_case"] = True
        number = SECTION_NUMBER.match(text) or NUMBER.match(text)
        if number:
            features["numbered"] = number.group(1) or number.group(0).strip()
        if NUMBERED_ITEM.match(text):
            features["numbered_item"] = True
        if PART_WORD.match(text):
            features["names_a_part"] = True
        if text.endswith(":"):
            features["ends_with_colon"] = True
        indent = int(element.attrs.get("indent", 0)) - reading.base_indent
        right = (reading.width or 0) - len(text) - indent
        if reading.width and indent >= 4 and abs(indent - right) <= 6:
            features["centered"] = True
        element.attrs["features"] = features


def _strongest_candidates(builder: _Builder) -> None:
    # A long file can have more lines that may be headings than the outline step is shown; the
    # ones that look most like headings are kept, wherever they are in the file
    if len(builder.candidates) <= MAX_CANDIDATES:
        return

    def strength(element_id: str) -> int:
        features = builder.elements[element_id].attrs.get("features", {})
        score = 3 * bool(features.get("capitals")) + 2 * bool(features.get("line_on_its_own"))
        named = ("numbered", "names_a_part", "numbered_item")
        score += 2 * any(features.get(name) for name in named)
        score += bool(features.get("title_case")) - bool(features.get("ends_with_colon"))
        return score

    ranked = sorted(builder.candidates, key=lambda e: (-strength(e), builder.candidates.index(e)))
    kept = set(ranked[:MAX_CANDIDATES])
    for element_id in builder.candidates:
        if element_id not in kept:
            builder.elements[element_id].attrs.pop("heading_like", None)
    builder.candidates[:] = [e for e in builder.candidates if e in kept]
    outline = next(e for e in builder.elements.values() if e.subtype == "document_outline")
    outline.attrs["candidates"] = list(builder.candidates)


def _accounted_for(source: str, builder: _Builder, reading: _Reading) -> bool:
    # Every letter and digit of the file is in the document model, in the order of the file,
    # or was a list marker or an underline that became structure
    kept = "".join(
        "".join(ALNUM.findall(_element_text(builder.elements[e])))
        for container in builder.containers
        for e in container.element_ids
    )
    original = "".join(ALNUM.findall(source))
    dropped = "".join(ALNUM.findall(" ".join(reading.dropped)))
    if Counter(original) != Counter(kept) + Counter(dropped):
        return False
    position = 0
    for character in kept:
        position = original.find(character, position)
        if position < 0:
            return False
        position += 1
    return True


def _element_text(element) -> str:
    if element.semantic_type == "figure":
        return str(element.attrs.get("art", ""))
    if element.semantic_type == "table":
        return " ".join(cell for row in element.attrs.get("rows", []) for cell in row)
    return str(element.content.get("text", ""))


def _plain_reading(source: str, main_file: str) -> DocumentIR:
    # The safe reading: each block a paragraph of its lines, nothing else
    raw_lines = source.split("\n")
    builder = _Builder(main_file, raw_lines)
    for block in _blocks([_line(number, text) for number, text in enumerate(raw_lines)]):
        bodies = [line.body for line in block]
        builder.add(
            "paragraph",
            " ".join(bodies),
            _span(block),
            "text_lines",
            attrs={"source_lines": bodies, "line_breaks": len(bodies) > 1, "verbatim": True},
        )
    if not builder.containers:
        builder.container()
    metadata: dict[str, str] = {}
    _finish(builder, metadata)
    issue = Issue(
        element_id=None,
        code="structure_not_read",
        severity="warning",
        message=(
            "The file's layout could not be read safely, so its headings, lists and tables were "
            "not marked. Its text is kept as it is."
        ),
        details={},
    )
    return DocumentIR(
        document_id=hashlib.sha256(source.encode("utf-8")).hexdigest()[:16],
        source_format="text",
        main_file=main_file,
        metadata=metadata,
        containers=builder.containers,
        elements=builder.elements,
        issues=[*builder.issues, issue],
    )


def _span(lines: list[Line]) -> tuple[int, int]:
    return lines[0].number, lines[-1].number + 1
