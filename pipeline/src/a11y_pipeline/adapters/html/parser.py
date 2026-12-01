import bisect
import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any

from a11y_pipeline.adapters.docx.parser import CAPTION, VAGUE_LINK_TEXT
from a11y_pipeline.adapters.html.contrast import plan_contrast
from a11y_pipeline.adapters.html.css import Styles
from a11y_pipeline.adapters.html.source import HEADINGS, Node, Page, Text, read_page
from a11y_pipeline.adapters.markdown.obsidian import find_asset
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

# A web page read into the document model. HTML says what most things are: <h2> is a heading,
# <li> an item, <img> a picture, <table> a table and <math> maths, so the structure is read, not
# guessed. Each element remembers the tag it came from, so a fix is written into that tag and
# nothing else. What a page shows as a heading only by its look (a short bold or large line) is
# offered to the outline step, as in a Word document.

BLOCKS = {
    "address", "article", "aside", "blockquote", "body", "center", "details", "dialog", "dd",
    "div", "dl", "dt", "fieldset", "figcaption", "figure", "footer", "form", "h1", "h2", "h3",
    "h4", "h5", "h6", "header", "hgroup", "hr", "li", "main", "menu", "nav", "ol", "p", "pre",
    "section", "summary", "table", "tbody", "thead", "tfoot", "tr", "td", "th", "caption", "ul",
    "legend", "html", "noscript", "iframe", "video", "audio", "math", "svg", "select",
    "textarea", "object", "canvas",
}  # fmt: skip
# A line set this much larger than the page's text may be a heading
LARGER = 1.2
PSEUDO_HEADING_WORDS = 12
NEARBY_BLOCKS = 2
MAX_CANDIDATES = 300
WORD = re.compile(r"[^\W\d_]{2}")
SENTENCE_ENDS = (".", ",", ";", ":", "!", ")")
HEADING_NAME = re.compile(r"(^|[-_\s])(title|heading|header|subtitle|subhead|headline)", re.I)
# A tiny or "spacer" picture only holds the layout open
SPACER_NAME = re.compile(r"(spacer|blank|pixel|clear|transparent|shim)\.(gif|png)$", re.I)
SPACER_SIDE = 3
LANGUAGE_CODE = re.compile(r"^[a-zA-Z]{2,3}(-[a-zA-Z0-9]{1,8})*$")
DATA_URI = re.compile(r"^data:([\w.+-]+/[\w.+-]+)?(;[\w=.+-]+)*?(;base64)?,", re.IGNORECASE)
TYPED_BULLET = re.compile(r"^\s*([•◦▪▫‣∙·*\-–]|\(?\d{1,2}[.)])\s+\S")
TEX_DELIMITERS = re.compile(r"\\\(|\\\[|\$\$")
# Scripts that draw maths, colour code or count visitors, and never move the page's parts
KNOWN_SCRIPTS = re.compile(
    r"mathjax|katex|highlight(\.min)?\.js|prism|googletagmanager|google-analytics|gtag|"
    r"polyfill|require\.js|plotly",
    re.IGNORECASE,
)
LABELLED_INPUTS = {"text", "email", "password", "search", "tel", "url", "number", "date",
                   "datetime-local", "month", "week", "time", "color", "file", "range",
                   "checkbox", "radio", ""}  # fmt: skip


@dataclass
class _Builder:
    page: Page
    styles: Styles
    main_file: str
    assets: set[str]
    allocator: IdAllocator = field(default_factory=IdAllocator)
    containers: list[Container] = field(default_factory=list)
    elements: dict[str, Element] = field(default_factory=dict)
    issues: list[Issue] = field(default_factory=list)
    headings: list[str] = field(default_factory=list)
    candidates: list[str] = field(default_factory=list)
    texts: list[str] = field(default_factory=list)
    # Which element each tag became, so a picture or link is reported with its block
    owners: dict[int, str] = field(default_factory=dict)
    # Tables used only for layout, whose cells hold the page's own text
    layout_tables: set[int] = field(default_factory=set)
    # Names given to frames and search boxes: the tag, the attribute and its value
    named: list[dict[str, Any]] = field(default_factory=list)
    # Exact changes to the page's tags: where, what was written, and what replaces it
    reshaped: list[dict[str, Any]] = field(default_factory=list)
    line_starts: list[int] = field(default_factory=list)
    body_px: float = 16.0

    def line(self, node: Node) -> int:
        # The 1-based line the tag starts on
        if node.start < 0:
            return 1
        return bisect.bisect_right(self.line_starts, node.start)

    def container(self) -> Container:
        if not self.containers:
            self.containers.append(Container(id=container_id(1), kind="section"))
        return self.containers[-1]

    def add(
        self,
        semantic: str,
        text: str,
        node: Node,
        native: str,
        attrs: dict[str, Any] | None = None,
        accessibility: Accessibility | None = None,
        subtype: str | None = None,
        content: dict[str, Any] | None = None,
    ) -> Element:
        container = self.container()
        element_id = self.allocator.allocate(container.id, semantic)  # type: ignore[arg-type]
        line = self.line(node)
        raw = self.page.source[node.start : node.start_end] if node.start >= 0 else ""
        element = Element(
            id=element_id,
            semantic_type=semantic,  # type: ignore[arg-type]
            subtype=subtype,
            content=content if content is not None else {"text": text},
            attrs={"node": node.index, "tag": node.tag, "line": line, **(attrs or {})},
            fingerprint=fingerprint_source(f"{native}|{node.index}|{raw}|{text}"),
            source=SourceRef(
                file=self.main_file,
                line_start=line,
                line_end=line,
                char_start=max(0, node.start),
                char_end=max(0, node.start_end),
                native_type=native,
            ),
            accessibility=accessibility or Accessibility(),
            fidelity=Fidelity(signature=fingerprint_source(f"{node.tag}|{text}")),
        )
        self.elements[element_id] = element
        container.element_ids.append(element_id)
        self.owners[node.index] = element_id
        if text:
            self.texts.append(text)
        return element

    def issue(
        self, node: Node | None, code: str, severity: str, message: str, **details: Any
    ) -> None:
        owner = None
        if node is not None:
            owner = next(
                (self.owners[n.index] for n in [node, *node.ancestors()] if n.index in self.owners),
                None,
            )
            details = {"line": self.line(node), **details}
        self.issues.append(
            Issue(
                element_id=owner,
                code=code,
                severity=severity,  # type: ignore[arg-type]
                message=message,
                details=details,
            )
        )


def parse_html(source: str, main_file: str, assets: set[str]) -> DocumentIR:
    # The document model of one web page; assets are the upload's other files, so a picture
    # beside the page is found
    page = read_page(source)
    styles = Styles(page)
    builder = _Builder(page, styles, main_file, assets)
    builder.line_starts = [0] + [match.end() for match in re.finditer("\n", source)]
    body = page.body()
    builder.body_px = (styles.style(body).font_px if body.tag == "body" else None) or 16.0
    metadata: dict[str, str] = {}
    if body.tag == "body":
        _element(body, builder)
    else:
        _visit(page.root, builder)
    if not builder.containers:
        builder.container()
    _page_checks(builder, metadata)
    _finish(builder, metadata)
    metadata["named"] = json.dumps(builder.named)
    metadata["reshaped"] = json.dumps(builder.reshaped)
    plan = plan_contrast(page, styles)
    metadata["colour_fixes"] = json.dumps([fix.as_dict() for fix in plan.fixes])
    for finding in plan.unfixed:
        node = page.nodes[finding.node]
        builder.issue(
            node,
            "low_contrast",
            "warning",
            f'Text on line {builder.line(node)} ("{finding.words}") has a contrast of '
            f"{finding.ratio:.1f}:1 and needs {finding.required:.1f}:1. It was not changed "
            f"because {finding.reason}. Choose a darker text colour or a lighter background.",
            ratio=round(finding.ratio, 2),
            required=finding.required,
        )
    return DocumentIR(
        document_id=hashlib.sha256(source.encode("utf-8", "replace")).hexdigest()[:16],
        source_format="html",
        main_file=main_file,
        metadata=metadata,
        containers=builder.containers,
        elements=builder.elements,
        issues=builder.issues,
    )


def _visit(node: Node, builder: _Builder) -> None:
    for child in node.elements():
        _element(child, builder)


def _hidden(node: Node, builder: _Builder) -> bool:
    return builder.styles.style(node).hidden or node.attrs.get("aria-hidden", "") == "true"


def _element(node: Node, builder: _Builder) -> None:
    tag = node.tag
    if tag in {"head", "script", "style", "template", "noscript", "title", "meta", "link"}:
        return
    if _hidden(node, builder):
        return
    role = node.attrs.get("role", "").strip().lower()
    if tag in HEADINGS or role == "heading":
        _heading(node, builder)
        _inline_findings(node, builder)
        return
    if tag == "table" and role not in {"presentation", "none"}:
        _table(node, builder)
        return
    if tag == "math":
        _formula(node, builder)
        return
    if tag == "img" or (tag == "input" and node.attrs.get("type", "").lower() == "image"):
        _figure(node, builder)
        return
    if tag in {"embed", "object"} and _shown_file(node) is not None:
        _figure(node, builder)
        return
    if tag in {"svg", "iframe", "video", "audio", "object", "canvas", "embed"}:
        _media(node, builder)
        return
    if tag in {"input", "select", "textarea", "button"}:
        _control(node, builder)
        return
    if tag in {"marquee", "blink"}:
        _stop_moving(node, builder)
    if tag == "a":
        _link(node, builder)
    if tag in BLOCKS:
        own = _own_text(node, builder)
        if own:
            if tag == "li":
                kind = node.parent.tag if node.parent is not None else ""
                builder.add(
                    "list_item",
                    own,
                    node,
                    "html_list_item",
                    attrs={"list": kind},
                )
                if kind not in {"ul", "ol", "menu"}:
                    builder.issue(
                        node,
                        "list_item_outside_list",
                        "warning",
                        f"An item on line {builder.line(node)} is not inside a list (<ul> or "
                        "<ol>), so a screen reader does not say it is part of one.",
                    )
            elif tag == "pre":
                builder.add("paragraph", own, node, "html_code", subtype="code")
            else:
                _paragraph(node, own, builder)
        if tag in {"ul", "ol"}:
            _list_shape(node, builder)
        _visit(node, builder)
        return
    _visit(node, builder)


def _own_text(node: Node, builder: _Builder) -> str:
    # The words a block shows itself, leaving out blocks inside it, which are read on their own
    parts: list[str] = []
    for child in node.children:
        if isinstance(child, Text):
            parts.append(child.text)
        elif child.tag == "br":
            parts.append("\n")
        elif child.tag in BLOCKS or _hidden(child, builder):
            parts.append(" ")
        elif child.tag in {"script", "style", "template"}:
            continue
        else:
            parts.append(_own_text(child, builder))
    return " ".join("".join(parts).split())


def _heading(node: Node, builder: _Builder) -> None:
    level = _heading_level(node)
    text = node.words()
    if builder.headings or builder.elements:
        if level <= 2:
            builder.containers.append(
                Container(id=container_id(len(builder.containers) + 1), kind="section")
            )
    pictures = [img.attrs.get("alt", "") for img in node.walk() if img.tag == "img"]
    element = builder.add(
        "heading",
        text,
        node,
        "html_heading",
        attrs={"level": level, "aria_level": node.attrs.get("aria-level")},
        accessibility=Accessibility(role=f"H{level}"),
    )
    if level <= 2 and builder.container().title_element_id is None:
        builder.container().title_element_id = element.id
    builder.headings.append(element.id)
    if not text and not any(alt.strip() for alt in pictures):
        builder.issue(
            node,
            "empty_heading",
            "warning",
            f"The heading on line {builder.line(node)} has no words, so a screen reader "
            "announces an empty heading. Put words in it or remove it.",
        )


def _heading_level(node: Node) -> int:
    written = node.attrs.get("aria-level", "").strip()
    if written.isdigit() and 1 <= int(written) <= 6:
        return int(written)
    if node.tag in HEADINGS:
        return int(node.tag[1])
    return 2


def _paragraph(node: Node, text: str, builder: _Builder) -> Element:
    # A short block shown in bold, larger, or named as a title may be a heading written
    # without a heading tag; the outline step decides
    features = _looks(node, text, builder)
    candidate = (
        features is not None
        and len(builder.candidates) < MAX_CANDIDATES
        and not any(_holds_no_headings(ancestor, builder) for ancestor in node.ancestors())
    )
    element = builder.add(
        "paragraph",
        text,
        node,
        "html_paragraph",
        attrs={"heading_like": "look", "features": features} if candidate else None,
    )
    if candidate:
        builder.candidates.append(element.id)
    return element


# A line inside these is part of something else, not a heading of the page
NOT_HEADING_PLACES = {
    "li", "blockquote", "a", "button", "nav", "footer", "label", "figcaption", "caption",
}  # fmt: skip


def _holds_no_headings(ancestor: Node, builder: _Builder) -> bool:
    if ancestor.tag in NOT_HEADING_PLACES:
        return True
    if ancestor.tag in {"td", "th", "table"}:
        # A table of data holds data; a table used for layout holds the page itself
        table = (
            ancestor
            if ancestor.tag == "table"
            else next((a for a in ancestor.ancestors() if a.tag == "table"), None)
        )
        return table is None or table.index not in builder.layout_tables
    return False


def _looks(node: Node, text: str, builder: _Builder) -> dict[str, object] | None:
    words = text.split()
    if not (0 < len(words) <= PSEUDO_HEADING_WORDS) or not WORD.search(text):
        return None
    if text.rstrip().endswith(SENTENCE_ENDS) or CAPTION.match(text):
        return None
    if node.tag not in {"p", "div", "span", "center", "font", "b", "strong", "section", "header"}:
        return None
    if any(child.tag == "br" or child.tag in BLOCKS for child in node.walk() if child is not node):
        return None
    runs = [child for child in _text_runs(node, builder) if child.text.strip()]
    if not runs:
        return None
    styles = [builder.styles.style(run.parent) for run in runs if run.parent is not None]
    bold = all(style.bold for style in styles)
    sizes = [style.font_px or builder.body_px for style in styles]
    larger = min(sizes) / builder.body_px if sizes else 1.0
    named = bool(
        HEADING_NAME.search(node.attrs.get("class", ""))
        or HEADING_NAME.search(node.attrs.get("id", ""))
    )
    if not (bold or larger >= LARGER or named):
        return None
    features: dict[str, object] = {"bold": bold, "line_on_its_own": True}
    if larger >= LARGER:
        features["size_compared_with_text"] = round(larger, 2)
    if named:
        features["named_as_title"] = True
    return features


def _text_runs(node: Node, builder: _Builder) -> list[Text]:
    runs: list[Text] = []
    for child in node.children:
        if isinstance(child, Text):
            runs.append(child)
        elif child.tag not in {"script", "style"} and not _hidden(child, builder):
            runs.extend(_text_runs(child, builder))
    return runs


def _inline_findings(node: Node, builder: _Builder) -> None:
    # Pictures, links and maths inside a heading are read like any other
    for child in node.walk():
        if child is node:
            continue
        if child.tag == "img":
            _figure(child, builder)
        elif child.tag == "a":
            _link(child, builder)
        elif child.tag == "math":
            _formula(child, builder)


def _shown_file(node: Node) -> str | None:
    # What a picture shows: an image's src, or the PDF or picture an <embed> or <object> shows,
    # as pandoc writes a PDF figure
    if node.tag in {"img", "input"}:
        return node.attrs.get("src", "").strip()
    src = (node.attrs.get("src") or node.attrs.get("data") or "").strip()
    kind = node.attrs.get("type", "").lower()
    picture = DATA_URI.match(src) is not None and re.match(
        r"data:(application/pdf|image/)", src, re.IGNORECASE
    )
    named = re.search(r"\.(pdf|png|jpe?g|gif|webp)$", src.split("?", 1)[0], re.IGNORECASE)
    if picture or named or kind == "application/pdf" or kind.startswith("image/"):
        return src
    return None


def _figure(node: Node, builder: _Builder) -> None:
    src = _shown_file(node) or ""
    alt = node.attrs.get("alt") if node.tag in {"img", "input"} else None
    role = node.attrs.get("role", "").strip().lower()
    named = (node.attrs.get("aria-label", "") or node.attrs.get("aria-labelledby", "")).strip()
    data = DATA_URI.match(src) is not None
    remote = src.startswith(("http://", "https://", "//"))
    resolved = (
        None if data or remote or not src else find_asset(src, builder.main_file, builder.assets)
    )
    occurrence = 0
    text = (alt or "").strip()
    usable = bool(text) and not is_junk_alt(text) and not _is_file_name(text, src)
    in_link = _link_owner(node)
    link_without_words = in_link is not None and not _link_words(in_link, node)
    attrs: dict[str, Any] = {
        "src": "" if data else src,
        "embedded": data,
        "asset": resolved,
        "remote": remote,
        "occurrence": occurrence,
        "existing_alt": alt,
        "nearby": _nearby(builder),
        "contains_picture": True,
        "in_link": in_link is not None,
    }
    if data:
        attrs["kind"] = (DATA_URI.match(src).group(1) or "image").lower()  # type: ignore[union-attr]
    if src.lower().startswith("data:application/pdf") or src.lower().split("?")[0].endswith(".pdf"):
        attrs["kind"] = "application/pdf"
    accessibility = Accessibility(status="needs_description")
    if usable or named:
        accessibility = Accessibility(alt_text=text or named, status="done", locked=True)
    elif (alt is not None and not text and not link_without_words) or role in {
        "presentation",
        "none",
    }:
        # The author marked the picture as decoration
        accessibility = Accessibility(alt_text="", decorative=True, status="done", locked=True)
    elif _spacer(node, src):
        attrs["mark_decorative"] = True
        accessibility = Accessibility(alt_text="", decorative=True, status="done")
    elif not data and not resolved:
        accessibility = Accessibility(status="missing_asset")
    builder.add(
        "figure",
        "",
        node,
        "html_image",
        attrs=attrs,
        accessibility=accessibility,
        subtype="image",
        content={},
    )
    if accessibility.status != "missing_asset":
        return
    line = builder.line(node)
    if remote:
        builder.issue(
            node,
            "remote_image_not_described",
            "error",
            f"The picture {src} on line {line} is on the web and has no description. Write one "
            "in its alt text, or save the picture beside the page and upload both so it can be "
            "described.",
            src=src,
        )
    else:
        builder.issue(
            node,
            "missing_image",
            "warning",
            f"The picture {src or '(no file named)'} on line {line} was not uploaded, so it "
            "could not be described. Upload it with the page, or write a description in its "
            "alt text.",
            src=src,
        )


def _spacer(node: Node, src: str) -> bool:
    sizes = [node.attrs.get("width", ""), node.attrs.get("height", "")]
    tiny = any(
        size.strip().rstrip("px").isdigit() and int(size.strip().rstrip("px")) <= SPACER_SIDE
        for size in sizes
    )
    return tiny or bool(SPACER_NAME.search(PurePosixPath(src.split("?", 1)[0]).name))


def _link_owner(node: Node) -> Node | None:
    return next((a for a in node.ancestors() if a.tag == "a" and "href" in a.attrs), None)


def _link_words(link: Node, leaving_out: Node | None = None) -> str:
    words = link.words()
    if (link.attrs.get("aria-label", "") or link.attrs.get("title", "")).strip():
        return words or "named"
    pictures = [
        img.attrs.get("alt", "").strip()
        for img in link.walk()
        if img.tag == "img" and img is not leaving_out
    ]
    return " ".join([words, *pictures]).strip()


def _is_file_name(text: str, src: str) -> bool:
    name = PurePosixPath(src.split("?", 1)[0]).name.lower()
    stem = name.rsplit(".", 1)[0]
    lowered = text.strip().lower()
    return (
        bool(name)
        and lowered in {name, stem}
        or bool(re.fullmatch(r"[\w-]+\.(png|jpe?g|gif|svg|webp|bmp)", lowered))
    )


def _nearby(builder: _Builder) -> list[str]:
    container = builder.container()
    texts = [
        str(builder.elements[e].content.get("text", ""))
        for e in container.element_ids
        if builder.elements[e].semantic_type in {"paragraph", "list_item", "heading"}
        and builder.elements[e].subtype is None
    ]
    return [text[:400] for text in texts if text][-NEARBY_BLOCKS - 1 :]


def _link(node: Node, builder: _Builder) -> None:
    if "href" not in node.attrs:
        return
    words = _link_words(node)
    line = builder.line(node)
    pictures_to_describe = any(
        img.tag == "img" and not img.attrs.get("alt", "").strip() for img in node.walk()
    )
    if not words and not pictures_to_describe:
        builder.issue(
            node,
            "link_without_text",
            "error",
            f"A link on line {line} has no words, so a screen reader can only read its address.",
            href=node.attrs.get("href", ""),
        )
    elif words.lower().strip(" .") in VAGUE_LINK_TEXT:
        builder.issue(
            node,
            "vague_link_text",
            "warning",
            f'A link on line {line} reads only "{words}", which says nothing out of context. '
            "Use words that say where it goes, such as the page's name.",
            text=words,
        )


def _table(node: Node, builder: _Builder) -> None:
    rows: list[list[str]] = []
    header_cells: list[list[bool]] = []
    for row in _rows(node):
        cells = [cell for cell in row.elements() if cell.tag in {"td", "th"}]
        rows.append([cell.words() for cell in cells])
        header_cells.append([cell.tag == "th" for cell in cells])
    has_headers = any(any(row) for row in header_cells)
    nested = any(child.tag == "table" for child in node.walk() if child is not node)
    columns = max((len(row) for row in rows), default=0)
    blocks = any(
        child.tag in HEADINGS | {"ul", "ol", "form", "iframe", "nav"}
        for child in node.walk()
        if child is not node
    )
    named = node.find("caption") is not None or bool(node.attrs.get("summary", "").strip())
    layout = not has_headers and not named and (nested or columns <= 1 or len(rows) <= 1 or blocks)
    first_row_header = bool(header_cells) and bool(header_cells[0]) and all(header_cells[0])
    first_column_header = (
        bool(rows)
        and all(row and row[0] for row in header_cells[1:])
        and any(row[0] for row in header_cells[1:] if row)
    )
    element = builder.add(
        "table",
        # A layout table's words are read cell by cell as the page's own
        "" if layout else "\n".join(" | ".join(row) for row in rows),
        node,
        "html_table",
        attrs={
            "rows": rows,
            "header_rows": 1 if first_row_header else 0,
            "row_headers": first_column_header,
            "layout": layout,
            "header_cells": sum(sum(row) for row in header_cells),
        },
    )
    if layout:
        # A table used only to place things side by side is said to be one; its contents are
        # read as the page's own
        element.attrs["mark_layout"] = True
        builder.layout_tables.add(node.index)
        _visit_cells(node, builder)
        return
    line = builder.line(node)
    promoted = [] if has_headers else _header_row(node, builder)
    if promoted:
        # The first row is set apart as a header already, in bold or as the table's head; its
        # cells become header cells that keep the look they had
        element.attrs["promote_header_row"] = [cell.index for cell in promoted]
        element.attrs["header_rows"] = 1
        element.attrs["header_cells"] = len(promoted)
    elif not has_headers:
        builder.issue(
            node,
            "table_without_headers",
            "warning",
            f"The table on line {line} has no header cells (<th>), so its columns have no names a "
            "screen reader can announce. Make its first row <th> cells.",
        )
    for row in _rows(node):
        for cell in row.elements():
            if cell.tag == "th" and not cell.words() and not cell.find("img"):
                builder.issue(
                    cell,
                    "table_header_empty",
                    "warning",
                    f"The table on line {line} has an empty header cell, so that column has no "
                    "name. Put a name in it.",
                )
                break
    for child in node.walk():
        if child is node:
            continue
        if child.tag == "img":
            _figure(child, builder)
        elif child.tag == "a":
            _link(child, builder)
        elif child.tag == "math":
            _formula(child, builder)
        elif child.tag in {"iframe", "video", "audio", "svg", "object", "embed"}:
            _media(child, builder)
        elif child.tag in {"input", "select", "textarea", "button"}:
            _control(child, builder)


def _header_row(table: Node, builder: _Builder) -> list[Node]:
    # The first row's cells, when they head the columns: the row is the table's <thead>, or
    # every cell's words are bold, with rows of data below. Not when the page's styles name
    # table cells, as a rule for td would stop reaching a header cell.
    rows = _rows(table)
    if len(rows) < 2 or _css_names_cells(builder):
        return []
    cells = [cell for cell in rows[0].elements() if cell.tag == "td"]
    if len(cells) < 2 or any(cell.start < 0 for cell in cells):
        return []
    if any(
        int(cell.attrs.get("rowspan", "1") or 1) > 1
        for cell in cells
        if cell.attrs.get("rowspan", "1").isdigit()
    ):
        return []
    in_head = rows[0].parent is not None and rows[0].parent.tag == "thead"
    if in_head:
        return cells
    for cell in cells:
        runs = [run for run in _text_runs(cell, builder) if run.text.strip()]
        if not runs or not all(builder.styles.style(run.parent).bold for run in runs if run.parent):
            return []
    body = [cell for row in rows[1:] for cell in row.elements() if cell.tag == "td"]
    plain = [
        cell
        for cell in body
        if any(
            not builder.styles.style(run.parent).bold
            for run in _text_runs(cell, builder)
            if run.text.strip() and run.parent
        )
    ]
    return cells if plain else []


def _css_names_cells(builder: _Builder) -> bool:
    for rule in builder.styles.sheet.rules:
        for selector in rule.selectors:
            if not selector.parts:
                return True
            if any(compound["tag"] in {"td", "th", "tr"} for compound, _ in selector.parts):
                return True
    return False


def _visit_cells(table: Node, builder: _Builder) -> None:
    for row in _rows(table):
        for cell in row.elements():
            if cell.tag in {"td", "th"} and not _hidden(cell, builder):
                own = _own_text(cell, builder)
                if own:
                    _paragraph(cell, own, builder)
                _visit(cell, builder)


def _rows(table: Node) -> list[Node]:
    rows: list[Node] = []
    for child in table.elements():
        if child.tag == "tr":
            rows.append(child)
        elif child.tag in {"thead", "tbody", "tfoot"}:
            rows.extend(row for row in child.elements() if row.tag == "tr")
    return rows


def _stop_moving(node: Node, builder: _Builder) -> None:
    # Text that moves or blinks cannot be paused, so it is shown standing still: <marquee>
    # becomes a <div> and <blink> a <span>, with the same words
    source = builder.page.source
    still = "div" if node.tag == "marquee" else "span"
    edits = _rename(source, node, still)
    line = builder.line(node)
    if edits is None:
        builder.issue(
            node,
            "moving_text",
            "warning",
            f"Line {line} has text that moves or blinks (<{node.tag}>), which distracts and "
            "cannot be paused. Show it as ordinary text.",
        )
        return
    builder.reshaped.extend(edits)
    builder.issue(
        node,
        "moving_text_stopped",
        "info",
        f"The moving text on line {line} (<{node.tag}>) now stands still, as moving text that "
        "cannot be paused is hard to read and distracts from the rest of the page.",
    )


def _rename(source: str, node: Node, name: str) -> list[dict[str, Any]] | None:
    # The edits that change an element's tag name in its start and end tags
    if node.start < 0:
        return None
    written = source[node.start + 1 : node.start + 1 + len(node.tag)]
    if written.lower() != node.tag:
        return None
    edits = [
        {
            "start": node.start + 1,
            "end": node.start + 1 + len(node.tag),
            "old": written,
            "new": name,
        }
    ]
    if node.end is not None:
        closing = source[node.end + 2 : node.end + 2 + len(node.tag)]
        if closing.lower() == node.tag:
            edits.append(
                {
                    "start": node.end + 2,
                    "end": node.end + 2 + len(node.tag),
                    "old": closing,
                    "new": name,
                }
            )
    return edits


def _list_shape(node: Node, builder: _Builder) -> None:
    strays = [child for child in node.elements() if child.tag not in {"li", "script", "template"}]
    strays = [stray for stray in strays if not _move_into_item(stray, builder)]
    items = [child for child in node.elements() if child.tag == "li"]
    if strays and not items and all(stray.tag in {"ul", "ol"} for stray in strays):
        # A list holding only lists, as LibreOffice indents a list, only indents: it is said
        # to be no list of its own, and the lists inside stay lists
        if node.start >= 0 and "role" not in node.attrs:
            builder.named.append({"node": node.index, "name": "role", "value": "presentation"})
            return
    if strays:
        builder.issue(
            node,
            "list_contains_other",
            "warning",
            f"The list on line {builder.line(node)} holds <{strays[0].tag}> directly, not only "
            "items (<li>), so a screen reader may count its items wrongly.",
        )


def _move_into_item(stray: Node, builder: _Builder) -> bool:
    # A list written straight after an item's end tag, as LibreOffice writes sub-lists, belongs
    # to that item: its </li> moves to after the sub-list. The page looks the same.
    if stray.tag not in {"ul", "ol"} or stray.end_end is None or stray.parent is None:
        return False
    siblings = stray.parent.elements()
    before = siblings[: siblings.index(stray)]
    if not before or before[-1].tag != "li" or before[-1].end is None:
        return False
    item = before[-1]
    source = builder.page.source
    if source[item.end_end : stray.start].strip():
        return False
    closing = source[item.end : item.end_end]
    builder.reshaped.append({"start": item.end, "end": item.end_end, "old": closing, "new": ""})
    builder.reshaped.append(
        {"start": stray.end_end, "end": stray.end_end, "old": "", "new": closing}
    )
    return True


def _formula(node: Node, builder: _Builder) -> None:
    text = node.words()
    tex = ""
    for child in node.walk():
        if child.tag == "annotation" and "tex" in child.attrs.get("encoding", "").lower():
            tex = child.words()
    alttext = (node.attrs.get("alttext", "") or node.attrs.get("aria-label", "")).strip()
    builder.add(
        "formula",
        tex or text,
        node,
        "html_math",
        attrs={"alttext": alttext, "tex_annotation": tex},
        accessibility=Accessibility(status="done", role="MathML", alt_text=alttext or None),
        content={"text": tex or text, "tex": tex},
    )


def _media(node: Node, builder: _Builder) -> None:
    line = builder.line(node)
    tag = node.tag
    named = any(
        node.attrs.get(name, "").strip() for name in ("title", "aria-label", "aria-labelledby")
    )
    if tag == "svg":
        titled = any(child.tag == "title" and child.words() for child in node.elements())
        if not (named or titled) and node.attrs.get("role", "") not in {"presentation", "none"}:
            builder.issue(
                node,
                "svg_without_name",
                "warning",
                f"The drawing (<svg>) on line {line} has no name, so a screen reader skips it or "
                'reads its parts. Add role="img" and aria-label="…" with a description, or '
                'aria-hidden="true" if it is decoration.',
            )
        return
    if tag == "iframe" and not named:
        title = _frame_title(node, builder)
        if title and node.start >= 0:
            builder.named.append({"node": node.index, "name": "title", "value": title})
            builder.issue(
                node,
                "frame_titled",
                "info",
                f'The embedded frame on line {line} was given the title "{title}", from where it '
                "comes from and the part of the page it is in. Change it if it should say more.",
                title=title,
            )
        else:
            builder.issue(
                node,
                "frame_without_title",
                "warning",
                f"An embedded frame on line {line} has no title, so a screen reader cannot say "
                'what it holds. Add title="…" to the <iframe>.',
            )
    if tag == "video":
        tracks = [
            child
            for child in node.walk()
            if child.tag == "track"
            and child.attrs.get("kind", "subtitles").lower() in {"captions", "subtitles"}
        ]
        if not tracks:
            builder.issue(
                node,
                "media_without_captions",
                "warning",
                f'The video on line {line} has no captions (<track kind="captions">). Add a '
                "captions file so people who cannot hear it can follow.",
            )
    if tag == "audio":
        builder.issue(
            node,
            "audio_needs_transcript",
            "info",
            f"The recording on line {line} needs a transcript on the page for people who cannot "
            "hear it.",
        )
    if tag in {"video", "audio"} and "autoplay" in node.attrs:
        builder.issue(
            node,
            "media_autoplay",
            "warning",
            f"The {tag} on line {line} plays on its own, which talks over a screen reader. "
            "Remove autoplay.",
        )
    if tag in {"object", "embed", "canvas"} and not named:
        builder.issue(
            node,
            "embedded_content_unnamed",
            "warning",
            f"The embedded content (<{tag}>) on line {line} has no name or text alternative, so "
            "a screen reader cannot say what it is.",
        )


# What a frame from a known site holds
FRAME_SOURCES = (
    (re.compile(r"(^|\.)(youtube(-nocookie)?\.com|youtu\.be)$"), "YouTube video"),
    (re.compile(r"(^|\.)vimeo\.com$"), "Vimeo video"),
    (re.compile(r"(kaltura|mediaspace|panopto|echo360|zoom)\."), "Video"),
    (re.compile(r"(^|\.)docs\.google\.com$"), "Google document"),
    (re.compile(r"(^|\.)(maps\.google\.com|google\.com)$"), "Map"),
    (re.compile(r"(^|\.)(office|sharepoint|onedrive)\.(com|live\.com)$"), "Office document"),
    (re.compile(r"(^|\.)desmos\.com$"), "Desmos graph"),
    (re.compile(r"(^|\.)geogebra\.org$"), "GeoGebra applet"),
)


def _frame_title(node: Node, builder: _Builder) -> str:
    # What the frame is, from where it comes from, and the heading of the part it is in
    src = node.attrs.get("src", "").strip()
    host = re.sub(r"^(https?:)?//", "", src).split("/", 1)[0].split(":", 1)[0].lower()
    if not host or not re.search(r"[a-z]", host):
        return ""
    kind = next((name for pattern, name in FRAME_SOURCES if pattern.search(host)), "")
    if kind == "Google document":
        path = src.lower()
        kind = (
            "Google form"
            if "/forms/" in path
            else "Google Slides presentation"
            if "/presentation/" in path
            else "Google spreadsheet"
            if "/spreadsheets/" in path
            else "Google document"
        )
    if kind == "Map" and "/maps" not in src.lower() and not host.startswith("maps."):
        kind = ""
    kind = kind or f"Embedded content from {host.removeprefix('www.')}"
    title = builder.container().title_element_id
    heading = builder.elements[title].content.get("text", "") if title else ""
    nearest = next(
        (
            builder.elements[e]
            for e in reversed(builder.container().element_ids)
            if builder.elements[e].semantic_type == "heading"
        ),
        None,
    )
    heading = str(nearest.content.get("text", "")) if nearest is not None else str(heading)
    return f"{kind}: {heading}" if heading.strip() else kind


SEARCH_NAMES = {"q", "query", "search", "s", "keywords", "searchterm"}


def _control(node: Node, builder: _Builder) -> None:
    line = builder.line(node)
    kind = node.attrs.get("type", "").lower()
    if node.tag == "input" and kind in {"hidden", "submit", "reset", "button", "image"}:
        if (
            kind in {"submit", "reset", "button"}
            and "value" in node.attrs
            and not node.attrs["value"].strip()
        ):
            builder.issue(
                node,
                "button_without_text",
                "error",
                f"A button on line {line} has no words, so a screen reader cannot say "
                "what it does.",
            )
        return
    if node.tag == "button":
        if not _link_words(node):
            builder.issue(
                node,
                "button_without_text",
                "error",
                f"A button on line {line} has no words, so a screen reader cannot say what it "
                'does. Put words in it or give it aria-label="…".',
            )
        return
    if node.tag == "input" and kind not in LABELLED_INPUTS:
        return
    if _labelled(node, builder.page):
        return
    names = {node.attrs.get("name", "").lower(), node.attrs.get("id", "").lower()}
    if node.tag == "input" and node.start >= 0 and (kind == "search" or names & SEARCH_NAMES):
        # A search box says what it is for by its kind or its name
        builder.named.append({"node": node.index, "name": "aria-label", "value": "Search"})
        return
    builder.issue(
        node,
        "form_field_without_label",
        "error",
        f"A form field on line {line} has no label, so a screen reader cannot say what to enter. "
        'Add <label for="…"> with the field\'s id.',
    )


def _labelled(node: Node, page: Page) -> bool:
    if any(
        node.attrs.get(name, "").strip()
        for name in ("aria-label", "aria-labelledby", "title", "placeholder")
    ):
        return True
    if any(ancestor.tag == "label" for ancestor in node.ancestors()):
        return True
    field_id = node.attrs.get("id", "").strip()
    return bool(field_id) and any(
        other.tag == "label" and other.attrs.get("for", "").strip() == field_id
        for other in page.nodes
    )


def _page_checks(builder: _Builder, metadata: dict[str, str]) -> None:
    page = builder.page
    html = page.first("html")
    language = (html.attrs.get("lang", "") if html is not None else "").strip()
    if language and not LANGUAGE_CODE.match(language):
        metadata["language_invalid"] = language
        language = ""
    metadata["language"] = language
    # Word writes the language on the body; it is the page's language too
    body = page.first("body")
    written = (body.attrs.get("lang", "") if body is not None else "").strip()
    if not language and LANGUAGE_CODE.match(written):
        metadata["language_written"] = written
    title = page.first("title")
    metadata["title"] = title.words() if title is not None else ""
    metadata["doctype"] = "yes" if page.doctype else ""
    scripts = [node for node in page.nodes if node.tag == "script"]
    metadata["scripts"] = str(len(scripts))
    if scripts:
        builder.issue(
            None,
            "scripts_not_run",
            "info",
            f"This page runs {len(scripts)} script(s). It was checked as it shows before they "
            "run; anything they add or change was not checked.",
        )
        if any(
            "mathjax" in s.attrs.get("src", "").lower() or "katex" in s.attrs.get("src", "").lower()
            for s in scripts
        ) and TEX_DELIMITERS.search(page.body().text()):
            builder.issue(
                None,
                "maths_needs_script",
                "info",
                "The page's maths is drawn by MathJax or KaTeX when it opens, which also reads it "
                "aloud; it was left as written.",
            )
    for node in page.nodes:
        if node.tag == "meta":
            equiv = node.attrs.get("http-equiv", "").lower()
            if equiv == "refresh":
                builder.issue(
                    node,
                    "page_refreshes",
                    "warning",
                    "The page reloads or moves to another page on its own, which can take away "
                    "what someone was reading. Remove the refresh.",
                )
            if node.attrs.get("name", "").lower() == "viewport" and _blocks_zoom(
                node.attrs.get("content", "")
            ):
                metadata["viewport_fix"] = str(node.index)
    _main_landmark(builder, metadata)
    _typed_lists(builder)


def _main_landmark(builder: _Builder, metadata: dict[str, str]) -> None:
    # A page without a main landmark gets one: the wrapper that already holds everything is
    # named as it, or the body's content is put inside <main> when nothing on the page could
    # look or work differently for it
    page = builder.page
    if any(node.tag == "main" or node.attrs.get("role", "") == "main" for node in page.nodes):
        return
    body = page.first("body")
    if body is None:
        # A page written without a body tag, such as the body of a Canvas page, has its
        # content put inside <main> as it stands
        if any(node.tag in {"frameset", "frame"} for node in page.nodes) or not builder.elements:
            return
        if not _scripts_may_move_things(page) and not _css_reaches_body_children(builder):
            metadata["main_wrap"] = "yes"
        return
    if body.start < 0:
        return
    shown = [
        child
        for child in body.elements()
        if child.tag not in {"script", "style", "noscript", "template"}
        and not _hidden(child, builder)
    ]
    loose = any(isinstance(child, Text) and child.text.strip() for child in body.children)
    if (
        len(shown) == 1
        and not loose
        and shown[0].tag in {"div", "section", "article"}
        and "role" not in shown[0].attrs
    ):
        metadata["main_role"] = str(shown[0].index)
        return
    display, _ = builder.styles.declared(body).get("display", (None, False))
    if display is not None and display.value.lower() not in {"block", ""}:
        return
    if _scripts_may_move_things(page) or _css_reaches_body_children(builder):
        return
    metadata["main_wrap"] = "yes"


def _scripts_may_move_things(page: Page) -> bool:
    # A script may look for what is directly inside the body. Maths, code highlighting and
    # visitor counts do not; anything else might
    for node in page.nodes:
        if node.tag != "script":
            continue
        kind = node.attrs.get("type", "").lower()
        if kind and "javascript" not in kind and kind != "module":
            continue
        src = node.attrs.get("src", "").lower()
        if src:
            if not KNOWN_SCRIPTS.search(src):
                return True
            continue
        code = page.source[node.start_end : node.end] if node.end is not None else ""
        if re.search(r"body|childNodes|children|firstChild|lastChild|insertBefore|innerHTML", code):
            return True
    return False


def _css_reaches_body_children(builder: _Builder) -> bool:
    # "body > div" stops matching once the div is inside <main>, and a rule for main would
    # start to apply
    for rule in builder.styles.sheet.rules:
        for selector in rule.selectors:
            parts = selector.parts
            if not parts:
                return True
            for index, (compound, _) in enumerate(parts):
                if compound["tag"] == "main" or "main" in compound["classes"]:
                    return True
                if index and compound["tag"] in {"body", "*"} and parts[index - 1][1] in {">"}:
                    return True
            if parts[0][0]["tag"] == "*" and len(parts) > 1:
                return True
    return False


def _blocks_zoom(content: str) -> bool:
    text = content.lower().replace(" ", "")
    scale = re.search(r"maximum-scale=([\d.]+)", text)
    return (
        "user-scalable=no" in text
        or "user-scalable=0" in text
        or (scale is not None and float(scale.group(1) or 0) < 2)
    )


def _typed_lists(builder: _Builder) -> None:
    # Lines that start with "•" or "1." one after another are a list typed as text
    run: list[Element] = []
    order = [e for c in builder.containers for e in c.element_ids]
    for element_id in [*order, ""]:
        element = builder.elements.get(element_id)
        if (
            element is not None
            and element.semantic_type == "paragraph"
            and TYPED_BULLET.match(str(element.content.get("text", "")))
        ):
            run.append(element)
            continue
        if len(run) >= 2:
            builder.issues.append(
                Issue(
                    element_id=run[0].id,
                    code="typed_list",
                    severity="warning",
                    message=(
                        f"Lines {run[0].attrs['line']}–{run[-1].attrs['line']} look like a list "
                        "typed with bullets or numbers, so a screen reader does not say it is a "
                        "list or how many items it has. Make it a <ul> or <ol>."
                    ),
                    details={"line": run[0].attrs["line"]},
                )
            )
        run = []


def _top_heading(builder: _Builder) -> None:
    # A page with no level 1 heading whose first heading opens the page and has no other
    # heading at its level or above, such as make4ht's <h2> title or a Canvas page's first
    # <h2>, is headed by it
    headings = [builder.elements[e] for e in builder.headings]
    if not headings or any(int(h.attrs["level"]) == 1 for h in headings):
        return
    first = headings[0]
    level = int(first.attrs["level"])
    if any(int(h.attrs["level"]) <= level for h in headings[1:]):
        return
    order = [e for c in builder.containers for e in c.element_ids]
    before = [
        e for e in order[: order.index(first.id)] if builder.elements[e].semantic_type != "figure"
    ]
    if len(before) > 2:
        return
    first.attrs["source_level"] = level
    first.attrs["level"] = 1
    first.accessibility.role = "H1"


def _finish(builder: _Builder, metadata: dict[str, str]) -> None:
    # The outline step decides lines shown as headings and, when the page has none, a title
    _top_heading(builder)
    _describe_candidates(builder)
    texts = [text for text in builder.texts if text]
    guessed = metadata.pop("language_written", "") or guess_language(texts)
    if not metadata.get("language") and guessed:
        metadata["language_proposed"] = guessed
    title = metadata.get("title", "")
    first_heading = next(
        (builder.elements[e] for e in builder.headings if builder.elements[e].attrs["level"] == 1),
        None,
    )
    if not title and first_heading is not None and str(first_heading.content["text"]).strip():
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
                    "The page has no headings, so a screen reader user cannot jump between its "
                    "parts. Start each part with a heading (<h2>)."
                ),
                details={},
            )
        )


def _describe_candidates(builder: _Builder) -> None:
    order = [e for container in builder.containers for e in container.element_ids]
    for element_id in builder.candidates:
        element = builder.elements[element_id]
        after = order[order.index(element_id) + 1 :]
        following = next(
            (builder.elements[e] for e in after if builder.elements[e].semantic_type != "figure"),
            None,
        )
        features = dict(element.attrs.get("features") or {})
        if following is not None:
            features["followed_by"] = following.semantic_type.replace("_", " ")
            features["next_words"] = " ".join(str(following.content.get("text", "")).split()[:8])
        element.attrs["features"] = features
