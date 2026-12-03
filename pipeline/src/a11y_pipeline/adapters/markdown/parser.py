import hashlib
import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any

from latex2mathml.converter import convert
from markdown_it import MarkdownIt
from markdown_it.token import Token
from mdit_py_plugins.dollarmath import dollarmath_plugin
from mdit_py_plugins.footnote import footnote_plugin
from mdit_py_plugins.front_matter import front_matter_plugin
from mdit_py_plugins.tasklists import tasklists_plugin

from a11y_pipeline.adapters.docx.parser import CAPTION, VAGUE_LINK_TEXT
from a11y_pipeline.adapters.markdown.obsidian import (
    embed_parts,
    find_asset,
    is_image,
    obsidian_plugin,
    wikilink_words,
)
from a11y_pipeline.adapters.pptx.parser import is_junk_alt
from a11y_pipeline.adapters.pptx.structure import guess_language
from a11y_pipeline.ir.ids import IdAllocator, container_id, fingerprint_source
from a11y_pipeline.ir.models import (
    Accessibility,
    Container,
    DocumentIR,
    Element,
    Fidelity,
    Issue,
    SourceRef,
)

# A Markdown file read into the document model. Markdown says what each block is: "#" is a
# heading, "-" an item, "![...](...)" a picture, a pipe table a table and "$$" maths. So the
# structure is read, not guessed, and every element keeps the lines it came from, so a fix is
# written back into exactly those lines and nothing else.

# A line that is only bold or only emphasis, and short, is often used as a heading
PSEUDO_HEADING_WORDS = 12
# The surrounding text a picture's description is given
NEARBY_BLOCKS = 2
FRONT_MATTER_KEY = re.compile(r"^(\w[\w-]*)\s*:\s*(.*?)\s*$")
HTML_IMG = re.compile(r"<img\b[^>]*>", re.IGNORECASE)
HTML_ATTRIBUTE = re.compile(r'([\w:-]+)\s*=\s*("[^"]*"|\'[^\']*\'|[^\s>]+)')
HTML_IFRAME = re.compile(r"<iframe\b[^>]*>", re.IGNORECASE)
# What a line set wholly in bold or emphasis is made of
EMPHASIS_PARTS = {
    "text", "strong_open", "strong_close", "em_open", "em_close", "code_inline", "math_inline",
}  # fmt: skip
# A heading has at least one word, not only numbers or symbols
WORD = re.compile(r"[^\W\d_]{2}")
# A line that ends like this is a sentence, not a heading; a heading may ask a question
SENTENCE_ENDS = (".", ",", ";", ":", "!", ")")
# The outline step is shown at most this many lines that may be headings
MAX_CANDIDATES = 300
FENCE = re.compile(r"^ {0,3}(```|~~~)")
# Lines that would start a heading, list, quote or table if they were not inside maths
BLOCK_START = re.compile(r"^\s*(=+\s*$|-+\s*$|\#|[-+*>|]\s|\d+[.)]\s)")
HTML_TABLE = re.compile(r"<table\b.*?</table>", re.IGNORECASE | re.DOTALL)
# An Obsidian block id at the end of a line, such as " ^a1b2c3", which is never shown
INLINE_CODE = re.compile(r"(`+)(?!`).*?(?<!`)\1(?!`)")
BLOCK_ID = re.compile(r"(?:^|\s+)\^[\w-]*[A-Za-z][\w-]*\s*$")


def markdown_parser() -> MarkdownIt:
    # CommonMark with the extensions course notes use: GitHub tables and strikethrough, task
    # lists, footnotes, front matter, $ maths and what Obsidian adds
    parser = MarkdownIt("commonmark", {"html": True}).enable(["table", "strikethrough"])
    parser.use(front_matter_plugin)
    parser.use(dollarmath_plugin, double_inline=True)
    parser.use(footnote_plugin)
    parser.use(tasklists_plugin)
    parser.use(obsidian_plugin)
    guard_maths_blocks(parser)
    return parser


def guard_maths_blocks(parser: MarkdownIt) -> None:
    # "$$" opens a block of maths only when its closing "$$" ends a line; "$$ ... $$ where x
    # is ..." is displayed maths inside a paragraph, as pandoc and MathJax read it
    rule = next(r.fn for r in parser.block.ruler.__rules__ if r.name == "math_block")

    def guarded(state, start: int, end: int, silent: bool) -> bool:
        first = state.src[state.bMarks[start] + state.tShift[start] : state.eMarks[start]]
        if first.startswith("$$"):
            rest = state.src[state.bMarks[start] + state.tShift[start] + 2 :]
            close = rest.find("$$")
            if close >= 0 and rest[close + 2 :].split("\n", 1)[0].strip():
                return False
        return rule(state, start, end, silent)

    parser.block.ruler.at("math_block", guarded)


@dataclass
class _Builder:
    main_file: str
    lines: list[str]
    allocator: IdAllocator = field(default_factory=IdAllocator)
    containers: list[Container] = field(default_factory=list)
    elements: dict[str, Element] = field(default_factory=dict)
    issues: list[Issue] = field(default_factory=list)
    headings: list[str] = field(default_factory=list)
    candidates: list[str] = field(default_factory=list)
    texts: list[str] = field(default_factory=list)

    def container(self) -> Container:
        if not self.containers:
            self.containers.append(Container(id=container_id(1), kind="section"))
        return self.containers[-1]

    def add(
        self,
        semantic: str,
        text: str,
        lines: tuple[int, int],
        native: str,
        attrs: dict[str, Any] | None = None,
        accessibility: Accessibility | None = None,
        subtype: str | None = None,
        content: dict[str, Any] | None = None,
    ) -> Element:
        container = self.container()
        element_id = self.allocator.allocate(container.id, semantic)  # type: ignore[arg-type]
        raw = "\n".join(self.lines[lines[0] : lines[1]])
        element = Element(
            id=element_id,
            semantic_type=semantic,  # type: ignore[arg-type]
            subtype=subtype,
            content=content if content is not None else {"text": text},
            attrs={"lines": [lines[0], lines[1]], **(attrs or {})},
            fingerprint=fingerprint_source(f"{native}|{lines[0]}|{raw}"),
            source=SourceRef(
                file=self.main_file,
                line_start=lines[0] + 1,
                line_end=max(lines[0] + 1, lines[1]),
                char_start=0,
                char_end=0,
                native_type=native,
            ),
            accessibility=accessibility or Accessibility(),
            fidelity=Fidelity(signature=fingerprint_source(raw)),
        )
        self.elements[element_id] = element
        container.element_ids.append(element_id)
        if text:
            self.texts.append(text)
        return element


def protect_maths(source: str) -> str:
    # Maths-aware renderers read "$$ ... $$" before anything else, so a line inside it such as
    # "=" or "- x" is maths, not a heading underline or a list. Such lines are indented four
    # spaces, which makes them carry on the paragraph; the line count is kept, so every
    # element still points at its own lines.
    lines = source.split("\n")
    open_maths = False
    fenced = False
    for number, line in enumerate(lines):
        stripped = line.strip()
        if FENCE.match(line):
            fenced = not fenced
            continue
        if fenced:
            continue
        if open_maths and BLOCK_START.match(line):
            lines[number] = "    " + line
        if stripped == "$$":
            continue
        if line.count("$$") % 2 == 1:
            open_maths = not open_maths
    return "\n".join(lines)


def hide_comments(source: str) -> str:
    # What Obsidian never shows: comments between "%%" and block ids at the ends of lines.
    # A "%%" in code or maths is text, and one without a partner is text too, so a file that
    # is not from Obsidian loses nothing. The line count is kept.
    lines = source.split("\n")
    marks: list[tuple[int, int]] = []
    shown_lines: set[int] = set()
    fenced = open_maths = False
    for number, line in enumerate(lines):
        if FENCE.match(line):
            fenced = not fenced
            continue
        if fenced:
            continue
        if open_maths:
            open_maths = not _toggles_maths(line)
            continue
        shown_lines.add(number)
        code = [range(m.start(), m.end()) for m in INLINE_CODE.finditer(line)]
        marks.extend(
            (number, m.start())
            for m in re.finditer("%%", line)
            if not any(m.start() in span for span in code)
        )
        if _toggles_maths(line):
            open_maths = True
    if len(marks) % 2:
        marks.pop()
    hidden: dict[int, list[tuple[int, int]]] = {}
    for (first, start), (last, end) in zip(marks[::2], marks[1::2], strict=True):
        for number in range(first, last + 1):
            begin = start if number == first else 0
            stop = end + 2 if number == last else len(lines[number])
            hidden.setdefault(number, []).append((begin, stop))
    for number in shown_lines:
        line = lines[number]
        for begin, stop in sorted(hidden.get(number, []), reverse=True):
            line = line[:begin] + line[stop:]
        if line != lines[number] or BLOCK_ID.search(line):
            lines[number] = BLOCK_ID.sub("", line)
    return "\n".join(lines)


def _toggles_maths(line: str) -> bool:
    return line.strip() == "$$" or line.count("$$") % 2 == 1


def parse_markdown(source: str, main_file: str, assets: set[str]) -> DocumentIR:
    # The document model of one Markdown file; assets are the bundle's other files, so a
    # picture whose file was not uploaded is known
    lines = source.split("\n")
    tokens = markdown_parser().parse(protect_maths(hide_comments(source)))
    builder = _Builder(main_file, lines)
    metadata: dict[str, str] = {}
    _read_blocks(tokens, builder, metadata, assets, main_file)
    if not builder.containers:
        builder.container()
    _finish(builder, metadata)
    return DocumentIR(
        document_id=hashlib.sha256(source.encode("utf-8")).hexdigest()[:16],
        source_format="markdown",
        main_file=main_file,
        metadata=metadata,
        containers=builder.containers,
        elements=builder.elements,
        issues=builder.issues,
    )


def _read_blocks(
    tokens: list[Token],
    builder: _Builder,
    metadata: dict[str, str],
    assets: set[str],
    main_file: str,
) -> None:
    depth = 0
    quotes = 0
    lists: list[str] = []
    item_lines: list[tuple[int, int]] = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        kind = token.type
        if kind == "front_matter":
            metadata.update(_front_matter(token.content))
        elif kind == "blockquote_open":
            quotes += 1
        elif kind == "blockquote_close":
            quotes -= 1
        elif kind in {"bullet_list_open", "ordered_list_open"}:
            lists.append(f"{len(builder.elements)}-{depth}")
            depth += 1
        elif kind in {"bullet_list_close", "ordered_list_close"}:
            depth -= 1
            lists.pop()
        elif kind == "list_item_open":
            item_lines.append(_span(token))
        elif kind == "list_item_close":
            item_lines.pop()
        elif kind == "heading_open":
            inline = tokens[index + 1]
            level = int(token.tag[1])
            if builder.headings or builder.elements:
                if level <= 2:
                    builder.containers.append(
                        Container(id=container_id(len(builder.containers) + 1), kind="section")
                    )
            text = _plain(inline)
            element = builder.add(
                "heading",
                text,
                _span(token),
                "markdown_heading",
                attrs={"level": level, "setext": token.markup in {"=", "-"}},
                accessibility=Accessibility(role=f"H{level}"),
            )
            if level <= 2 and builder.container().title_element_id is None:
                builder.container().title_element_id = element.id
            builder.headings.append(element.id)
            _inline_findings(inline, element, builder, assets, main_file)
            index += 2
        elif kind == "paragraph_open":
            inline = tokens[index + 1]
            lines = _span(token)
            if depth and item_lines and item_lines[-1][0] == lines[0]:
                element = builder.add(
                    "list_item",
                    _plain(inline),
                    item_lines[-1],
                    "markdown_list_item",
                    attrs={"level": depth, "list_id": f"list-{lists[-1]}"},
                )
            else:
                # Only a paragraph of its own, outside lists and quotes, can be a heading
                element = _paragraph(inline, lines, builder, depth == 0 and quotes == 0)
            _inline_findings(inline, element, builder, assets, main_file)
            index += 2
        elif kind in {"math_block", "math_block_label", "amsmath"} or (
            kind == "fence" and token.info.strip().lower() == "math"
        ):
            tex = token.content.strip()
            builder.add(
                "formula",
                tex,
                _span(token),
                "markdown_math",
                accessibility=_maths_accessibility(tex),
                content={"text": tex, "tex": tex},
            )
        elif kind in {"fence", "code_block"}:
            builder.add(
                "paragraph",
                token.content.rstrip("\n"),
                _span(token),
                "markdown_code",
                subtype="code",
                attrs={"language": token.info.strip()},
            )
        elif kind == "table_open":
            index = _table(tokens, index, builder)
        elif kind == "html_block":
            _html_block(token, builder, assets, main_file)
        elif kind == "hr":
            pass
        index += 1


def _paragraph(
    inline: Token, lines: tuple[int, int], builder: _Builder, outermost: bool
) -> Element:
    # A one-line paragraph set wholly in bold or emphasis, or a short line of plain words that
    # does not end a sentence, may be a heading written without "#"; the outline step decides
    text = _plain(inline)
    children = [
        child
        for child in inline.children or []
        if child.type != "softbreak" and not (child.type == "text" and not child.content)
    ]
    emphasised = (
        len(children) >= 3
        and children[0].type in {"strong_open", "em_open"}
        and children[-1].type in {"strong_close", "em_close"}
        and all(child.type in EMPHASIS_PARTS for child in children)
    )
    plain = (
        bool(children)
        and all(child.type in {"text", "code_inline", "math_inline"} for child in children)
        and not text.rstrip().endswith(SENTENCE_ENDS)
    )
    one_line = lines[1] - lines[0] == 1
    candidate = (
        outermost
        and one_line
        and bool(WORD.search(text))
        and (emphasised or plain)
        and 0 < len(text.split()) <= PSEUDO_HEADING_WORDS
        and not CAPTION.match(text)
        and len(builder.candidates) < MAX_CANDIDATES
    )
    element = builder.add(
        "paragraph",
        text,
        lines,
        "markdown_paragraph",
        attrs={"heading_like": "emphasis" if emphasised else "plain"} if candidate else None,
    )
    if candidate:
        builder.candidates.append(element.id)
    return element


def _inline_findings(
    inline: Token, owner: Element, builder: _Builder, assets: set[str], main_file: str
) -> None:
    # Pictures become figure elements of their own, placed after the block that holds them;
    # links whose words say nothing out of context are reported
    for child in _walk(inline.children or []):
        if child.type == "image":
            alt = _plain_children(child.children or [])
            _figure(
                builder, owner, str(child.attrs.get("src", "")), alt, "markdown", assets, main_file
            )
        elif child.type == "html_inline":
            for tag in HTML_IMG.findall(child.content):
                attributes = _attributes(tag)
                _figure(
                    builder,
                    owner,
                    attributes.get("src", ""),
                    attributes.get("alt"),
                    "html",
                    assets,
                    main_file,
                )
        elif child.type == "obsidian_embed":
            _embed(child, builder, owner, assets, main_file)
        elif child.type == "link_open":
            _link(child, inline, builder, owner)
        elif child.type == "math_inline_double":
            # "$$ ... $$" inside a paragraph is displayed maths, read aloud like any other
            tex = child.content.strip()
            lines = (owner.attrs["lines"][0], owner.attrs["lines"][1])
            builder.add(
                "formula",
                tex,
                lines,
                "markdown_math_inline_display",
                accessibility=_maths_accessibility(tex),
                content={"text": tex, "tex": tex},
            )


def _embed(
    token: Token, builder: _Builder, owner: Element, assets: set[str], main_file: str
) -> None:
    # "![[shot.png]]" is a picture; "![[Other note]]" shows another note or file, which the
    # web page can only name
    target = str(token.meta["target"])
    if is_image(target):
        alt, width = embed_parts(str(token.meta["extra"]))
        _figure(builder, owner, target, alt, "obsidian", assets, main_file, width)
        return
    line = owner.attrs["lines"][0] + 1
    builder.issues.append(
        Issue(
            element_id=owner.id,
            code="embedded_file_not_shown",
            severity="warning",
            message=(
                f"Line {line} shows {target} inside these notes. The web page names it but "
                "cannot show what is in it; copy what matters into these notes."
            ),
            details={"line": line, "target": target},
        )
    )


def _figure(
    builder: _Builder,
    owner: Element,
    src: str,
    alt: str | None,
    syntax: str,
    assets: set[str],
    main_file: str,
    width: int | None = None,
) -> None:
    lines = (owner.attrs["lines"][0], owner.attrs["lines"][1])
    occurrence = sum(
        1
        for element in builder.elements.values()
        if element.semantic_type == "figure"
        and element.attrs.get("src") == src
        and element.attrs.get("lines") == list(lines)
    )
    resolved = find_asset(src, main_file, assets)
    found = resolved is not None
    remote = src.startswith(("http://", "https://", "data:"))
    text = (alt or "").strip()
    usable = bool(text) and not is_junk_alt(text) and not _is_file_name(text, src)
    status = "done" if usable else "needs_description"
    if not usable and not found:
        status = "missing_asset"
    attrs = {
        "src": src,
        "asset": resolved,
        "width": width,
        "remote": remote,
        "syntax": syntax,
        "occurrence": occurrence,
        "existing_alt": alt,
        "nearby": _nearby(builder, owner),
        "contains_picture": True,
    }
    accessibility = Accessibility(status=status)
    if usable:
        # A description the author wrote is kept as theirs
        accessibility = Accessibility(alt_text=text, status="done", locked=True)
    builder.add(
        "figure",
        "",
        lines,
        f"markdown_image_{syntax}",
        attrs=attrs,
        accessibility=accessibility,
        subtype="image",
        content={},
    )
    if status == "missing_asset" and remote:
        # A picture on the web is not fetched, so its description is the author's to write
        builder.issues.append(
            Issue(
                element_id=None,
                code="remote_image_not_described",
                severity="error",
                message=(
                    f"The picture {src} on line {lines[0] + 1} is on the web and has no "
                    "description. Write one in its alt text, or save the picture with your notes "
                    "and upload it so it can be described."
                ),
                details={"src": src, "line": lines[0] + 1},
            )
        )
    elif status == "missing_asset":
        builder.issues.append(
            Issue(
                element_id=None,
                code="missing_image",
                severity="warning",
                message=f"The picture {src} was not uploaded, so it could not be described.",
                details={"src": src, "line": lines[0] + 1},
            )
        )


def _link(open_token: Token, inline: Token, builder: _Builder, owner: Element) -> None:
    children = inline.children or []
    start = children.index(open_token)
    words: list[str] = []
    for child in children[start + 1 :]:
        if child.type == "link_close":
            break
        if child.type in {"text", "code_inline", "math_inline"}:
            words.append(child.content)
        if child.type == "image":
            words.append(_plain_children(child.children or []))
    text = " ".join(" ".join(words).split())
    line = owner.attrs["lines"][0] + 1
    if not text:
        builder.issues.append(
            Issue(
                element_id=owner.id,
                code="link_without_text",
                severity="error",
                message=(
                    f"A link on line {line} has no words, so a screen reader can only read its "
                    "address."
                ),
                details={"line": line, "href": str(open_token.attrs.get("href", ""))},
            )
        )
    elif text.lower().strip(" .") in VAGUE_LINK_TEXT:
        builder.issues.append(
            Issue(
                element_id=owner.id,
                code="vague_link_text",
                severity="warning",
                message=(
                    f'A link on line {line} reads only "{text}", which says nothing out of '
                    "context. Use words that say where it goes, such as the page's name."
                ),
                details={"line": line, "text": text},
            )
        )


def _table(tokens: list[Token], start: int, builder: _Builder) -> int:
    # A pipe table's header and body cells; a header row of empty cells names no column
    rows: list[list[str]] = []
    header_rows = 0
    index = start
    in_head = False
    while tokens[index].type != "table_close":
        token = tokens[index]
        if token.type == "thead_open":
            in_head = True
        elif token.type == "thead_close":
            in_head = False
        elif token.type == "tr_open":
            rows.append([])
            header_rows += in_head
        elif token.type == "inline":
            rows[-1].append(_plain(token))
        index += 1
    element = builder.add(
        "table",
        "\n".join(" | ".join(row) for row in rows),
        _span(tokens[start]),
        "markdown_table",
        attrs={"rows": rows, "header_rows": header_rows},
    )
    if header_rows and not any(cell.strip() for cell in rows[0]):
        line = element.attrs["lines"][0] + 1
        builder.issues.append(
            Issue(
                element_id=element.id,
                code="table_header_empty",
                severity="warning",
                message=(
                    f"The table on line {line} has an empty header row, so its columns have no "
                    "names. Put a name for each column in the first row."
                ),
                details={"line": line},
            )
        )
    for child in tokens[start:index]:
        if child.type == "inline":
            _inline_findings(child, element, builder, set(), builder.main_file)
    return index


def _html_block(token: Token, builder: _Builder, assets: set[str], main_file: str) -> None:
    # Raw HTML kept as it is; pictures in it are described and frames without a title and
    # tables without header cells are reported
    lines = _span(token)
    element = builder.add("paragraph", "", lines, "markdown_html", subtype="html")
    for tag in HTML_IMG.findall(token.content):
        attributes = _attributes(tag)
        _figure(
            builder,
            element,
            attributes.get("src", ""),
            attributes.get("alt"),
            "html",
            assets,
            main_file,
        )
    for tag in HTML_IFRAME.findall(token.content):
        if not _attributes(tag).get("title", "").strip():
            builder.issues.append(
                Issue(
                    element_id=element.id,
                    code="frame_without_title",
                    severity="warning",
                    message=(
                        f"An embedded frame on line {lines[0] + 1} has no title, so a screen "
                        'reader cannot say what it holds. Add title="…" to the <iframe>.'
                    ),
                    details={"line": lines[0] + 1},
                )
            )
    for table in HTML_TABLE.findall(token.content):
        if "<th" not in table.lower():
            builder.issues.append(
                Issue(
                    element_id=element.id,
                    code="table_header_unchecked",
                    severity="warning",
                    message=(
                        f"The HTML table on line {lines[0] + 1} has no header cells (<th>), so "
                        "its columns have no names a screen reader can announce."
                    ),
                    details={"line": lines[0] + 1},
                )
            )


def _finish(builder: _Builder, metadata: dict[str, str]) -> None:
    # The outline step decides lines used as headings, the title and the language together,
    # as for a Word document; skipped heading levels are fixed
    _describe_candidates(builder)
    texts = [text for text in builder.texts if text]
    guessed = guess_language(texts)
    if not metadata.get("lang") and guessed:
        metadata["language_proposed"] = guessed
    metadata["language"] = metadata.get("lang", "")
    title = metadata.get("title", "")
    first_heading = next(
        (builder.elements[e] for e in builder.headings if builder.elements[e].attrs["level"] == 1),
        None,
    )
    if not title and first_heading is not None:
        metadata["title_proposed"] = str(first_heading.content["text"])
    needs_title = not title and first_heading is None
    long_enough = sum(len(text.split()) for text in texts) >= 150
    needs_outline = bool(builder.candidates) or (needs_title and long_enough)
    first = builder.containers[0]
    element_id = builder.allocator.allocate(first.id, "unknown")
    builder.elements[element_id] = Element(
        id=element_id,
        semantic_type="unknown",
        subtype="document_outline",
        content={"text": ""},
        attrs={
            "candidates": list(builder.candidates),
            "headings": list(builder.headings),
            "foreign_runs": [],
            "needs_title": needs_title,
            "english_runs": [],
        },
        fingerprint=fingerprint_source(f"outline|{builder.main_file}"),
        source=SourceRef(
            file=builder.main_file,
            line_start=1,
            line_end=1,
            char_start=0,
            char_end=0,
            native_type="document",
        ),
        accessibility=Accessibility(status="needs_description" if needs_outline else "done"),
    )
    first.element_ids.insert(0, element_id)
    if not builder.headings and long_enough and not builder.candidates:
        builder.issues.append(
            Issue(
                element_id=None,
                code="no_headings",
                severity="warning",
                message=(
                    "The document has no headings, so a screen reader user cannot jump between "
                    "its parts. Start each part with a heading line such as '## Part name'."
                ),
                details={},
            )
        )


def _maths_accessibility(tex: str) -> Accessibility:
    # Maths the page shows as MathML is read aloud by screen readers from its structure; only
    # maths that cannot be converted needs a spoken reading written for it
    try:
        convert(tex)
    except Exception:  # noqa: BLE001 - any failure to convert means it needs reading aloud
        return Accessibility(status="needs_description")
    return Accessibility(status="done", role="MathML")


def _describe_candidates(builder: _Builder) -> None:
    # What the outline step is told about each line that may be a heading, in place of the
    # size and boldness a Word document has: whether it is bold, and what follows it
    order = [e for container in builder.containers for e in container.element_ids]
    for element_id in builder.candidates:
        element = builder.elements[element_id]
        after = order[order.index(element_id) + 1 :]
        following = next(
            (builder.elements[e] for e in after if builder.elements[e].semantic_type != "figure"),
            None,
        )
        features: dict[str, object] = {
            "bold": element.attrs.get("heading_like") == "emphasis",
            "line_on_its_own": True,
        }
        if following is not None:
            features["followed_by"] = following.semantic_type.replace("_", " ")
            features["next_words"] = " ".join(str(following.content.get("text", "")).split()[:8])
        element.attrs["features"] = features


def _front_matter(content: str) -> dict[str, str]:
    found: dict[str, str] = {}
    for line in content.splitlines():
        match = FRONT_MATTER_KEY.match(line)
        if match and match.group(1).lower() in {"title", "lang", "language"}:
            key = "lang" if match.group(1).lower() in {"lang", "language"} else "title"
            found[key] = match.group(2).strip().strip("'\"")
    return found


def _nearby(builder: _Builder, owner: Element) -> list[str]:
    container = builder.container()
    texts = [
        str(builder.elements[e].content.get("text", ""))
        for e in container.element_ids
        if builder.elements[e].semantic_type in {"paragraph", "list_item", "heading"}
        and builder.elements[e].subtype is None
    ]
    texts = [text for text in texts if text]
    return [text[:400] for text in texts[-NEARBY_BLOCKS - 1 :]]


def _is_file_name(text: str, src: str) -> bool:
    name = PurePosixPath(src.split("?", 1)[0]).name.lower()
    stem = name.rsplit(".", 1)[0]
    lowered = text.strip().lower()
    return lowered in {name, stem} or bool(
        re.fullmatch(r"[\w-]+\.(png|jpe?g|gif|svg|webp|bmp)", lowered)
    )


def _span(token: Token) -> tuple[int, int]:
    start, end = token.map or (0, 0)
    return start, end


def _walk(children: list[Token]):
    yield from children


def _plain(inline: Token) -> str:
    return " ".join(_plain_children(inline.children or []).split())


def _plain_children(children: list[Token]) -> str:
    words: list[str] = []
    for child in children:
        if child.type in {"text", "code_inline"}:
            words.append(child.content)
        elif child.type == "math_inline" or child.type == "math_inline_double":
            words.append(child.content)
        elif child.type == "wikilink":
            words.append(wikilink_words(child))
        elif child.type in {"softbreak", "hardbreak"}:
            words.append(" ")
    # A picture's alt text is its figure's, not the words of the paragraph around it
    return "".join(words)


def _attributes(tag: str) -> dict[str, str]:
    return {name.lower(): value.strip("'\"") for name, value in HTML_ATTRIBUTE.findall(tag)}
