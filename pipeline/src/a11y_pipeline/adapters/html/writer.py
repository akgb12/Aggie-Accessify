import difflib
import html
import json
import re
from dataclasses import dataclass

from lxml import etree

from a11y_pipeline.adapters.html.source import Node, Page, read_page, start_tag_attributes
from a11y_pipeline.adapters.markdown.writer import _new_alt, heading_levels
from a11y_pipeline.evaluation.html_checks import parse_page
from a11y_pipeline.ir.models import DocumentIR, Element, Issue
from a11y_pipeline.synthesis.plan import OutputOperation

# Fixes written into the page itself, each into the one tag it belongs to: a picture's
# description into its alt, a heading's level, header cells' scope, a layout table said to be
# one, the page's language and title, zoom allowed again, and a faint colour made readable where
# it is written. Nothing is restyled: a line shown as a heading is marked as one for screen
# readers without changing how it looks. Everything else stays byte for byte as the author wrote
# it, and the written page is read again to prove it.

# Attributes a fix may add or change; any other difference means the page changed
FIXED_ATTRIBUTES = {
    "alt",
    "role",
    "aria-level",
    "scope",
    "lang",
    "alttext",
    "aria-label",
    "aria-hidden",
}


@dataclass(frozen=True)
class WrittenPage:
    text: str
    diff: str
    issues: list[Issue]
    operations: list[OutputOperation]


@dataclass(frozen=True)
class _Edit:
    start: int
    end: int
    text: str
    # Edits at one place are written in the order they were made
    order: int


class _Edits:
    def __init__(self, page: Page) -> None:
        self.page = page
        self.edits: list[_Edit] = []
        self._added: dict[int, list[str]] = {}

    def replace(self, start: int, end: int, text: str) -> bool:
        if any(
            edit.start < end and start < edit.end for edit in self.edits if edit.end > edit.start
        ):
            return False
        self.edits.append(_Edit(start, end, text, len(self.edits)))
        return True

    def free(self, start: int, end: int) -> bool:
        return not any(e.start < end and start < e.end for e in self.edits if e.end > e.start)

    def prepend_style(self, node: Node, css: str) -> bool:
        # Put declarations first in the element's style attribute, or give it one
        for found, start, end in start_tag_attributes(self.page, node):
            if found != "style":
                continue
            written = self.page.source[start:end]
            equals = written.find("=")
            raw = written[equals + 1 :].strip() if equals >= 0 else ""
            quote = raw[0] if raw[:1] in {'"', "'"} else '"'
            inner = raw[1:-1] if raw[:1] in {'"', "'"} else raw
            if quote == '"' and '"' in inner:
                return False
            return self.replace(start, end, f"style={quote}{css}; {inner}{quote}")
        return self.set_attribute(node, "style", css)

    def insert(self, at: int, text: str) -> None:
        self.edits.append(_Edit(at, at, text, len(self.edits)))

    def set_attribute(self, node: Node, name: str, value: str) -> bool:
        # Change the attribute where it is written, or add it at the end of the start tag
        if node.start < 0:
            return False
        written = f'{name}="{_attribute_value(value)}"'
        for found, start, end in start_tag_attributes(self.page, node):
            if found == name:
                return self.replace(start, end, written)
        if name in self._added.get(node.index, []):
            return False
        self._added.setdefault(node.index, []).append(name)
        raw = self.page.source[node.start : node.start_end]
        closing = len(raw) - 2 if raw.endswith("/>") else len(raw) - 1
        while closing > 0 and raw[closing - 1].isspace():
            closing -= 1
        self.insert(node.start + closing, f" {written}")
        return True

    def apply(self, source: str) -> str:
        text = source
        for edit in sorted(self.edits, key=lambda e: (e.start, e.order), reverse=True):
            text = text[: edit.start] + edit.text + text[edit.end :]
        return text


def write_html(source: str, ir: DocumentIR, title: str, language: str) -> WrittenPage:
    page = read_page(source)
    edits = _Edits(page)
    operations: list[OutputOperation] = []
    issues: list[Issue] = []
    levels = heading_levels(ir)
    for element in ir.elements.values():
        node = _node(page, element)
        if element.subtype == "document_outline" or node is None:
            continue
        if element.id in levels:
            if _set_heading(edits, element, node, levels[element.id]):
                operations.append(
                    _operation(element, "set_heading_level", {"level": levels[element.id]})
                )
        elif element.semantic_type == "figure":
            alt = _new_alt(element)
            if alt is None:
                continue
            if node.tag in {"embed", "object"}:
                # An embedded PDF or picture is named for screen readers, or hidden from them
                # when it is decoration
                if not alt:
                    written = edits.set_attribute(node, "aria-hidden", "true")
                else:
                    written = edits.set_attribute(node, "aria-label", alt)
                    if node.attrs.get("role", "") != "img":
                        written = edits.set_attribute(node, "role", "img") and written
            else:
                written = edits.set_attribute(node, "alt", alt)
            if written:
                operations.append(_operation(element, "set_alt_text", {"alt": alt}))
            else:
                issues.append(_not_written(element))
        elif element.semantic_type == "table":
            operations.extend(_table(edits, element, node))
        elif element.semantic_type == "formula":
            tex = str(element.attrs.get("tex_annotation", ""))
            if tex and not element.attrs.get("alttext"):
                if edits.set_attribute(node, "alttext", tex):
                    operations.append(_operation(element, "set_maths_text", {"text": tex}))
    operations.extend(_page_fixes(edits, page, ir, title, language))
    text = edits.apply(source)
    diff = "".join(
        difflib.unified_diff(
            source.splitlines(keepends=True),
            text.splitlines(keepends=True),
            fromfile="original",
            tofile="updated",
        )
    )
    return WrittenPage(text=text, diff=diff, issues=issues, operations=operations)


def _node(page: Page, element: Element) -> Node | None:
    index = element.attrs.get("node")
    if not isinstance(index, int) or not 0 <= index < len(page.nodes):
        return None
    node = page.nodes[index]
    return node if node.tag == element.attrs.get("tag") else None


def _set_heading(edits: _Edits, element: Element, node: Node, level: int) -> bool:
    # A heading at the wrong level, or a line shown as a heading, is given its level for
    # screen readers; how it looks does not change
    if element.semantic_type == "heading":
        current = int(element.attrs.get("source_level", element.attrs.get("level", 1)))
        if current == level:
            return False
        return edits.set_attribute(node, "aria-level", str(level))
    added = edits.set_attribute(node, "role", "heading")
    return edits.set_attribute(node, "aria-level", str(level)) and added


def _table(edits: _Edits, element: Element, node: Node) -> list[OutputOperation]:
    promoted = element.attrs.get("promote_header_row") or []
    if promoted:
        return _promote_header_row(edits, element, promoted)
    if element.attrs.get("mark_layout"):
        if edits.set_attribute(node, "role", "presentation"):
            return [_operation(element, "mark_layout_table", {})]
        return []
    if any("headers" in cell.attrs for cell in node.walk()):
        # Cells already name their headers one by one
        return []
    scoped = 0
    for row in _rows(node):
        cells = [cell for cell in row.elements() if cell.tag in {"td", "th"}]
        whole_row = bool(cells) and all(cell.tag == "th" for cell in cells)
        in_head = row.parent is not None and row.parent.tag == "thead"
        for position, cell in enumerate(cells):
            if cell.tag != "th" or "scope" in cell.attrs:
                continue
            scope = "col" if whole_row or in_head or position > 0 else "row"
            if edits.set_attribute(cell, "scope", scope):
                scoped += 1
    if not scoped:
        return []
    return [_operation(element, "set_header_scope", {"cells": scoped})]


# What keeps a header cell looking like the data cell it was
KEEP_CELL_LOOK = "font-weight: inherit; text-align: inherit"


def _promote_header_row(edits: _Edits, element: Element, cells: list[int]) -> list[OutputOperation]:
    # Each <td> of the first row becomes <th scope="col">, with its look kept
    page = edits.page
    planned: list[tuple[int, int, str]] = []
    for index in cells:
        if index >= len(page.nodes):
            return []
        cell = page.nodes[index]
        name = page.source[cell.start + 1 : cell.start + 3]
        if cell.tag != "td" or name.lower() != "td":
            return []
        planned.append((cell.start + 1, cell.start + 3, "TH" if name.isupper() else "th"))
        if cell.end is not None:
            closing = page.source[cell.end + 2 : cell.end + 4]
            if closing.lower() == "td":
                planned.append((cell.end + 2, cell.end + 4, "TH" if closing.isupper() else "th"))
    if not all(edits.free(start, end) for start, end, _ in planned):
        return []
    for start, end, text in planned:
        edits.replace(start, end, text)
    for index in cells:
        cell = page.nodes[index]
        edits.prepend_style(cell, KEEP_CELL_LOOK)
        edits.set_attribute(cell, "scope", "col")
    return [_operation(element, "mark_header_row", {"cells": len(cells)})]


def _rows(table: Node) -> list[Node]:
    rows: list[Node] = []
    for child in table.elements():
        if child.tag == "tr":
            rows.append(child)
        elif child.tag in {"thead", "tbody", "tfoot"}:
            rows.extend(row for row in child.elements() if row.tag == "tr")
    return rows


def _page_fixes(
    edits: _Edits, page: Page, ir: DocumentIR, title: str, language: str
) -> list[OutputOperation]:
    operations: list[OutputOperation] = []
    html_node = page.first("html")
    top = page.doctype_end
    if not ir.metadata.get("language") and language:
        if html_node is not None:
            edits.set_attribute(html_node, "lang", language)
        else:
            edits.insert(top, f'<html lang="{_attribute_value(language)}">')
        operations.append(_page_operation(ir, "set_language", {"language": language}))
    if not ir.metadata.get("title", "").strip() and title:
        written = html.escape(title, quote=False)
        existing = page.first("title")
        if existing is not None and existing.end is not None:
            edits.replace(existing.start_end, existing.end, written)
        else:
            head = page.first("head")
            at = top
            if head is not None and head.start >= 0:
                charset = next(
                    (
                        child
                        for child in head.elements()
                        if child.tag == "meta" and "charset" in child.attrs
                    ),
                    None,
                )
                at = charset.start_end if charset is not None else head.start_end
            elif html_node is not None:
                at = html_node.start_end
            edits.insert(at, f"<title>{written}</title>")
        operations.append(_page_operation(ir, "set_title", {"title": title}))
    main_role = ir.metadata.get("main_role", "")
    if main_role.isdigit() and int(main_role) < len(page.nodes):
        if edits.set_attribute(page.nodes[int(main_role)], "role", "main"):
            operations.append(_page_operation(ir, "mark_main_content", {}))
    body = page.first("body")
    if ir.metadata.get("main_wrap"):
        if body is not None and body.start >= 0:
            opening = body.start_end
            closing = body.end if body.end is not None else _document_end(page)
        else:
            head = page.first("head")
            if head is not None and head.end_end is not None:
                opening = head.end_end
            elif html_node is not None and html_node.start >= 0:
                opening = html_node.start_end
            else:
                opening = top
            closing = _document_end(page)
        edits.insert(opening, "<main>")
        edits.insert(closing, "</main>")
        operations.append(_page_operation(ir, "wrap_main_content", {}))
    reshaped = json.loads(ir.metadata.get("reshaped", "[]"))
    if reshaped and all(page.source[e["start"] : e["end"]] == e["old"] for e in reshaped):
        if all(edits.free(e["start"], e["end"]) for e in reshaped if e["end"] > e["start"]):
            for edit in reshaped:
                if edit["end"] > edit["start"]:
                    edits.replace(edit["start"], edit["end"], edit["new"])
                else:
                    edits.insert(edit["start"], edit["new"])
            operations.append(_page_operation(ir, "reshape_tags", {"edits": len(reshaped)}))
    for named in json.loads(ir.metadata.get("named", "[]")):
        index = named.get("node")
        if isinstance(index, int) and index < len(page.nodes):
            if edits.set_attribute(page.nodes[index], named["name"], named["value"]):
                operations.append(
                    _page_operation(ir, "name_" + page.nodes[index].tag, {"text": named["value"]})
                )
    viewport = ir.metadata.get("viewport_fix")
    if viewport and viewport.isdigit() and int(viewport) < len(page.nodes):
        node = page.nodes[int(viewport)]
        allowed = _zoom_allowed(node.attrs.get("content", ""))
        if edits.set_attribute(node, "content", allowed):
            operations.append(_page_operation(ir, "allow_zoom", {"content": allowed}))
    for fix in json.loads(ir.metadata.get("colour_fixes", "[]")):
        if page.source[fix["start"] : fix["end"]] != fix["old"]:
            continue
        if edits.replace(fix["start"], fix["end"], fix["new"]):
            operations.append(
                _page_operation(
                    ir,
                    "set_text_colour",
                    {
                        "from": fix["old"],
                        "to": fix["new"],
                        "words": fix["words"],
                        "ratio_before": fix["ratio_before"],
                        "ratio_after": fix["ratio_after"],
                    },
                )
            )
    return operations


def _document_end(page: Page) -> int:
    html_node = page.first("html")
    if html_node is not None and html_node.end is not None:
        return html_node.end
    return len(page.source.rstrip())


def _zoom_allowed(content: str) -> str:
    # The viewport setting without what stops people zooming in
    parts = [part.strip() for part in re.split(r"[,;]", content) if part.strip()]
    kept = []
    for part in parts:
        name = part.split("=", 1)[0].strip().lower()
        if name in {"user-scalable", "maximum-scale"}:
            continue
        kept.append(part)
    return ", ".join(kept)


def verify_html(
    original: str, updated: str, colour_fixes: list[dict], wrapped: bool = False
) -> list[Issue]:
    # colour_fixes holds every exact edit planned before writing: colours, and tags renamed or
    # moved; the page with only those made is what the written page must match
    # Read the written page again: the same elements with the same words and attributes in
    # the same order, apart from the attributes fixes write, the title and the colours fixed
    recoloured = original
    for fix in sorted(colour_fixes, key=lambda item: item["start"], reverse=True):
        if recoloured[fix["start"] : fix["end"]] == fix["old"]:
            recoloured = recoloured[: fix["start"]] + fix["new"] + recoloured[fix["end"] :]
    after = _shape(updated)
    if wrapped:
        # The <main> put round the body's content is the one element a fix adds
        at = next((index for index, item in enumerate(after) if item[0] == "main"), None)
        if at is not None:
            after = after[:at] + after[at + 1 :]
    if _shape(recoloured) == after:
        return []
    return [
        Issue(
            element_id=None,
            code="content_changed",
            severity="veto",
            message="Writing the fixes changed the page's content, so the original was kept.",
            details={},
        )
    ]


def _shape(text: str) -> list[tuple]:
    if not text.strip():
        return []
    root = parse_page(text)
    found: list[tuple] = []
    for element in root.iter():
        tag = element.tag if isinstance(element.tag, str) else "#comment"
        if tag == "title" or (
            element.getparent() is not None and element.getparent().tag == "title"
        ):
            continue
        attributes = {
            name: value
            for name, value in element.attrib.items()
            if name not in FIXED_ATTRIBUTES
            and not (tag == "meta" and name == "content" and element.get("name") == "viewport")
            and not (tag == "iframe" and name == "title")
        }
        if tag == "th":
            # A first row made header cells keeps its look; it is the same row
            tag = "td"
            style = attributes.pop("style", "")
            style = style.removeprefix(KEEP_CELL_LOOK).removeprefix(";").strip()
            if style:
                attributes["style"] = style
        if tag in {"html", "head", "body"}:
            # Whether the parser builds these when the page leaves them out varies, so only
            # what the page wrote on them is compared
            if attributes:
                found.append((tag, tuple(sorted(attributes.items())), "", ""))
            continue
        content = element.text if tag != "#comment" else etree.tostring(element, encoding=str)
        found.append(
            (
                tag,
                tuple(sorted(attributes.items())),
                " ".join((content or "").split()),
                " ".join((element.tail or "").split()),
            )
        )
    return found


def _attribute_value(value: str) -> str:
    return value.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;")


def _not_written(element: Element) -> Issue:
    return Issue(
        element_id=element.id,
        code="tag_marker_missing",
        severity="error",
        message=(
            f"The picture on line {element.attrs.get('line')} could not be found again to write "
            "its description."
        ),
        details={"line": element.attrs.get("line")},
    )


def _operation(element: Element, operation: str, details: dict) -> OutputOperation:
    return OutputOperation(
        output="updated_source",
        operation=operation,
        element_id=element.id,
        source_file=element.source.file,
        details={"line": element.source.line_start, **details},
    )


def _page_operation(ir: DocumentIR, operation: str, details: dict) -> OutputOperation:
    return OutputOperation(
        output="updated_source",
        operation=operation,
        element_id=None,
        source_file=ir.main_file,
        details=details,
    )
