import difflib
import html
import re
from dataclasses import dataclass, field

from a11y_pipeline.adapters.markdown.parser import parse_markdown
from a11y_pipeline.adapters.markdown.writer import heading_levels
from a11y_pipeline.adapters.pptx.writer import decorative_now
from a11y_pipeline.adapters.text.parser import INLINE_DISPLAY, INLINE_TEX, URL
from a11y_pipeline.ir.models import DocumentIR, Element, Issue
from a11y_pipeline.synthesis.plan import OutputOperation

# A plain text file written as Markdown, so its structure is marked: headings with "#", lists
# with "-" and "1.", tables with pipes, code and drawings fenced, and each drawing described.
# The text's own characters are escaped so Markdown cannot read them as marks, and the written
# Markdown is read again: it must say exactly what the text said, element by element. An element
# whose Markdown reads back differently is written again with every symbol escaped, and if that
# fails too the whole file is kept as it is.

# Characters that start Markdown marks anywhere in a line
INLINE_MARKS = set("\\`*[]<>|$~^")
PUNCTUATION = set("!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~")
ENTITY = re.compile(r"&(?:#\d+|#x[0-9a-fA-F]+|[A-Za-z][A-Za-z0-9]*);")
LIST_LIKE = re.compile(r"^([-+*])(\s|$)")
NUMBER_LIKE = re.compile(r"^(\d{1,9})([.)])(\s|$)")
RULE_LIKE = re.compile(r"^[=\-]+\s*$")
# A drawing's fence; the web page hides the drawing from screen readers behind its description
DRAWING_INFO = "text-diagram"
MAX_REPAIRS = 50
DESCRIPTION_LEAD = "Diagram: "


@dataclass(frozen=True)
class WrittenText:
    text: str
    diff: str
    issues: list[Issue]
    operations: list[OutputOperation]


@dataclass
class _Draft:
    chunks: list[str] = field(default_factory=list)
    joins: list[str] = field(default_factory=list)
    expected: list[tuple[str, str, object]] = field(default_factory=list)

    def add(self, chunk: str, join: str = "\n\n") -> None:
        self.chunks.append(chunk)
        self.joins.append(join)

    def text(self) -> str:
        out = ""
        for index, (chunk, join) in enumerate(zip(self.chunks, self.joins, strict=True)):
            out += (join if index else "") + chunk
        return out + "\n"


def write_text_markdown(source: str, ir: DocumentIR) -> WrittenText:
    levels = heading_levels(ir)
    safe: set[str] = set()
    issues: list[Issue] = []
    for _ in range(MAX_REPAIRS):
        draft = _draft(ir, levels, safe)
        culprit = _first_difference(draft, ir.main_file)
        if culprit is None:
            break
        if culprit in safe:
            draft = _verbatim(source)
            issues.append(_kept_as_text())
            break
        safe.add(culprit)
    else:
        draft = _verbatim(source)
        issues.append(_kept_as_text())
    text = draft.text()
    operations = _operations(ir, levels) if not issues else []
    diff = "".join(
        difflib.unified_diff(
            source.splitlines(keepends=True),
            text.splitlines(keepends=True),
            fromfile="original",
            tofile="updated",
        )
    )
    return WrittenText(text=text, diff=diff, issues=issues, operations=operations)


def _draft(ir: DocumentIR, levels: dict[str, int], safe: set[str]) -> _Draft:
    draft = _Draft()
    lists = _Lists()
    previous: Element | None = None
    for container in ir.containers:
        for element_id in container.element_ids:
            element = ir.elements[element_id]
            if element.subtype == "document_outline":
                continue
            escape = _escape_all if element.id in safe else _escape
            if element.id in levels:
                _heading(draft, element, levels[element.id], escape)
                lists.end()
            elif element.semantic_type == "list_item":
                tight = (
                    previous is not None
                    and previous.semantic_type == "list_item"
                    and previous.attrs.get("list_id") == element.attrs.get("list_id")
                    and previous.attrs["lines"][1] == element.attrs["lines"][0]
                )
                lists.item(draft, element, escape, tight, element.id in safe)
            elif _joins(previous, element, levels, safe):
                # Lines of one block that the outline step left as text stay one block
                lines = [str(line) for line in element.attrs.get("source_lines", [])]
                body = [escape(line, start=True) for line in lines]
                draft.chunks[-1] += "\\\n" + "\\\n".join(body)
                element_id_, kind, words = draft.expected[-1]
                draft.expected[-1] = (element_id_, kind, str(words) + _norm(" ".join(lines)))
            else:
                lists.end()
                _block(draft, element, escape, element.id in safe)
            previous = element
    return draft


def _joins(
    previous: Element | None, element: Element, levels: dict[str, int], safe: set[str]
) -> bool:
    prose = {"text_line", "text_lines"}
    return (
        previous is not None
        and previous.source.native_type in prose
        and element.source.native_type in prose
        and previous.id not in levels
        and not {previous.id, element.id} & safe
        and previous.attrs["lines"][1] == element.attrs["lines"][0]
    )


class _Lists:
    # Where each nesting level's words start, and which marker the last list used, so two
    # lists in a row stay two lists
    def __init__(self) -> None:
        self.list_id: str | None = None
        self.columns: list[int] = []
        self.bullet = "*"
        self.delimiter = ")"

    def end(self) -> None:
        self.list_id = None
        self.columns = []

    def item(self, draft: _Draft, element: Element, escape, tight: bool, safe: bool) -> None:
        if element.attrs.get("list_id") != self.list_id:
            self.list_id = element.attrs.get("list_id")
            self.columns = []
            self.bullet = "-" if self.bullet == "*" else "*"
            self.delimiter = "." if self.delimiter == ")" else ")"
        level = min(int(element.attrs.get("level", 1)), len(self.columns) + 1)
        self.columns = self.columns[: level - 1]
        indent = self.columns[-1] if self.columns else 0
        lines = [str(line) for line in element.attrs.get("source_lines", [])]
        words = " ".join(lines)
        ordered = bool(element.attrs.get("ordered")) and not safe
        if ordered:
            marker = f"{element.attrs.get('number') or 1}{self.delimiter}"
        else:
            marker = self.bullet
            if element.attrs.get("keep_number") or (element.attrs.get("ordered") and safe):
                # The number stays in the words when the list cannot count it
                number = f"{element.attrs.get('number')}."
                lines = [f"{number} {lines[0]}", *lines[1:]] if lines else [number]
                words = f"{number} {words}"
        self.columns.append(indent + len(marker) + 1)
        chunk = " " * indent + f"{marker} {escape(' '.join(lines), start=True)}"
        draft.add(chunk, "\n" if tight else "\n\n")
        draft.expected.append((element.id, "list_item", _norm(words)))


def _heading(draft: _Draft, element: Element, level: int, escape) -> None:
    text = str(element.content.get("text", ""))
    if element.semantic_type == "list_item":
        # "1. Introduction" made a heading keeps its number
        number = element.attrs.get("marker_text") or ""
        text = f"{number} {text}".strip()
    written = escape(text, start=False)
    if written.endswith("#"):
        written = written[:-1] + "\\#"
    draft.add(f"{'#' * level} {written}")
    draft.expected.append((element.id, "heading", _norm(text)))


def _block(draft: _Draft, element: Element, escape, safe: bool) -> None:
    kind = element.semantic_type
    lines = [str(line) for line in element.attrs.get("source_lines", [])]
    if kind == "table" and not safe and element.attrs.get("headers") == "first_column":
        # Labels and their values: each label heads its row, which Markdown cannot say, so the
        # table is written in HTML, which Markdown readers show
        rows = [[str(cell) for cell in row] for row in element.attrs.get("rows", [])]
        body = "\n".join(
            "<tr>"
            + f'<th scope="row">{html.escape(row[0])}</th>'
            + "".join(f"<td>{html.escape(cell)}</td>" for cell in row[1:])
            + "</tr>"
            for row in rows
        )
        draft.add(f"<table>\n<tbody>\n{body}\n</tbody>\n</table>")
        draft.expected.append((element.id, "paragraph", ""))
        return
    if kind == "table" and not safe:
        rows = [[str(cell) for cell in row] for row in element.attrs.get("rows", [])]
        width = max(len(row) for row in rows)
        rows = [row + [""] * (width - len(row)) for row in rows]
        cells = [[escape(cell, start=False) for cell in row] for row in rows]
        table = ["| " + " | ".join(cells[0]) + " |", "|" + "---|" * width]
        table += ["| " + " | ".join(row) + " |" for row in cells[1:]]
        draft.add("\n".join(table))
        draft.expected.append(
            (element.id, "table", tuple(tuple(_norm(cell) for cell in row) for row in rows))
        )
        return
    if kind == "table":
        lines = [" ".join(row) for row in element.attrs.get("rows", [])]
        _lines(draft, element, lines, escape, breaks=True)
        return
    if kind == "formula" and not safe:
        tex = str(element.content.get("tex", ""))
        draft.add(f"$$\n{tex}\n$$")
        draft.expected.append((element.id, "formula", _norm(tex)))
        return
    if kind == "figure":
        art = str(element.attrs.get("art", ""))
        alt = _description(element)
        if alt:
            lead = escape(DESCRIPTION_LEAD + alt, start=True)
            draft.add(lead)
            draft.expected.append((element.id, "paragraph", _norm(DESCRIPTION_LEAD + alt)))
        info = DRAWING_INFO if alt is not None else "text"
        _fence(draft, element, art, info)
        return
    if element.subtype == "code" or kind == "formula":
        text = str(element.content.get("text", ""))
        if kind == "formula":
            text = str(element.content.get("tex", ""))
        _fence(draft, element, text, "")
        return
    if element.attrs.get("quote"):
        body = [escape(line, start=True) for line in lines]
        quoted = [f"> {line}\\" for line in body[:-1]] + [f"> {body[-1]}"]
        draft.add("\n".join(quoted))
        draft.expected.append((element.id, "paragraph", _norm(" ".join(lines))))
        return
    if not lines:
        lines = [str(element.content.get("text", ""))]
    _lines(draft, element, lines, escape, breaks=bool(element.attrs.get("line_breaks")))


def _lines(draft: _Draft, element: Element, lines: list[str], escape, breaks: bool) -> None:
    # Lines broken on purpose stay broken; a wrapped paragraph is one line, which Markdown shows
    # the same way, so maths wrapped over two lines is still read as maths
    if breaks:
        draft.add("\\\n".join(escape(line, start=True) for line in lines))
    else:
        draft.add(escape(" ".join(lines), start=True))
    draft.expected.append((element.id, "paragraph", _norm(" ".join(lines))))


def _fence(draft: _Draft, element: Element, text: str, info: str) -> None:
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    draft.add(f"{fence}{info}\n{text}\n{fence}")
    draft.expected.append((element.id, "code", _norm(text)))


def _description(element: Element) -> str | None:
    # The drawing's description, "" when it is decorative, None while it has none
    if decorative_now(element):
        return ""
    accessibility = element.accessibility
    if accessibility.alt_text and accessibility.status in {"model_generated", "done"}:
        return " ".join(accessibility.alt_text.split())
    return None


def _escape(text: str, start: bool) -> str:
    # The text's own characters, escaped where Markdown would read them as marks
    pieces: list[str] = []
    position = 0
    for begin, end, kind in _specials(text):
        pieces.append(_escape_plain(text[position:begin]))
        piece = text[begin:end]
        if kind == "url":
            piece = f"<{piece}>"
        elif kind == "display":
            # Displayed maths inside a sentence is shown in the sentence
            piece = f"${piece[2:-2].strip()}$"
        pieces.append(piece)
        position = end
    pieces.append(_escape_plain(text[position:]))
    written = "".join(pieces)
    return _line_start(written) if start else written


def _specials(text: str) -> list[tuple[int, int, str]]:
    # "$...$" holding TeX stays maths; a web address becomes a link
    found = [(m.start(), m.end(), "display") for m in INLINE_DISPLAY.finditer(text)]
    for match in INLINE_TEX.finditer(text):
        if not any(begin <= match.start() < end for begin, end, _ in found):
            found.append((match.start(), match.end(), "tex"))
    for match in URL.finditer(text):
        url = match.group(0).rstrip(".,;:!?)]}'\"")
        if not url.lower().startswith("http") or re.search(r"[%<>\\`]", url):
            continue
        if any(begin <= match.start() < end for begin, end, _ in found):
            continue
        found.append((match.start(), match.start() + len(url), "url"))
    return sorted(found)


def _escape_plain(text: str) -> str:
    out: list[str] = []
    for index, ch in enumerate(text):
        before = text[index - 1] if index else " "
        after = text[index + 1] if index + 1 < len(text) else " "
        if ch in INLINE_MARKS:
            out.append("\\" + ch)
        elif ch == "_" and not (before.isalnum() and after.isalnum()):
            out.append("\\_")
        elif ch == "&" and ENTITY.match(text, index):
            out.append("\\&")
        elif ch == "%" and before == "%":
            # "%%" starts an Obsidian comment
            out.append("\\%")
        elif ch == "=" and before == "=":
            # "==" starts an Obsidian highlight
            out.append("\\=")
        else:
            out.append(ch)
    return "".join(out)


def _line_start(line: str) -> str:
    # What a line starts with must not start a heading, list, quote or rule
    if line.startswith("#"):
        return "\\" + line
    if RULE_LIKE.match(line) or LIST_LIKE.match(line):
        return "\\" + line
    number = NUMBER_LIKE.match(line)
    if number:
        return number.group(1) + "\\" + line[len(number.group(1)) :]
    return line


def _escape_all(text: str, start: bool) -> str:
    # Every symbol escaped: the safe way to write a line whose marks were misread
    return "".join("\\" + ch if ch in PUNCTUATION else ch for ch in text)


def _norm(text: str) -> str:
    return re.sub(r"[\s$]+", "", text)


def _first_difference(draft: _Draft, main_file: str) -> str | None:
    # Read the Markdown again; the id of the first element that reads back differently
    written = parse_markdown(draft.text(), main_file, set())
    found: list[tuple[str, object]] = []
    for container in written.containers:
        for element_id in container.element_ids:
            element = written.elements[element_id]
            kind = element.semantic_type
            if element.subtype == "document_outline" or kind == "figure":
                continue
            if kind == "table":
                rows = element.attrs.get("rows", [])
                found.append(("table", tuple(tuple(_norm(str(c)) for c in row) for row in rows)))
            elif element.subtype == "code":
                found.append(("code", _norm(str(element.content.get("text", "")))))
            elif kind == "formula":
                found.append(("formula", _norm(str(element.content.get("tex", "")))))
            else:
                found.append((kind, _norm(str(element.content.get("text", "")))))
    for index, (element_id, kind, value) in enumerate(draft.expected):
        if index >= len(found) or found[index] != (kind, value):
            return element_id
    if len(found) > len(draft.expected):
        return draft.expected[-1][0] if draft.expected else None
    return None


def _verbatim(source: str) -> _Draft:
    # The whole file as it was, in one block of text
    draft = _Draft()
    longest = max((len(run) for run in re.findall(r"`+", source)), default=0)
    fence = "`" * max(3, longest + 1)
    draft.add(f"{fence}text\n{source.rstrip()}\n{fence}")
    return draft


def _kept_as_text() -> Issue:
    return Issue(
        element_id=None,
        code="structure_not_written",
        severity="warning",
        message=(
            "The file's headings, lists and tables could not be written safely, so its text is "
            "kept as it is in the Markdown and the web page."
        ),
        details={},
    )


def _operations(ir: DocumentIR, levels: dict[str, int]) -> list[OutputOperation]:
    operations = []
    for element_id, level in levels.items():
        element = ir.elements[element_id]
        if element.semantic_type != "heading":
            operations.append(_operation(element, "set_heading_level", {"level": level}))
    for element in ir.elements.values():
        if element.semantic_type == "figure" and _description(element):
            operations.append(
                _operation(element, "set_alt_text", {"alt": element.accessibility.alt_text})
            )
    return operations


def _operation(element: Element, operation: str, details: dict) -> OutputOperation:
    return OutputOperation(
        output="updated_source",
        operation=operation,
        element_id=element.id,
        source_file=element.source.file,
        details={"line": element.source.line_start, **details},
    )
