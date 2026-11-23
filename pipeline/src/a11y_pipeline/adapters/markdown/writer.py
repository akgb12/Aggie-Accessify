import difflib
import posixpath
import re
from dataclasses import dataclass
from pathlib import PurePosixPath
from urllib.parse import quote, unquote

from a11y_pipeline.adapters.markdown.obsidian import WIKI, resolve, split_alt_size
from a11y_pipeline.adapters.markdown.parser import HTML_IMG, parse_markdown
from a11y_pipeline.adapters.pptx.writer import decorative_now
from a11y_pipeline.ir.models import DocumentIR, Element, Issue
from a11y_pipeline.synthesis.plan import OutputOperation

# Fixes written into the Markdown itself, each into the lines it belongs to: a picture's
# description into its alt text, a line used as a heading made a heading, and a heading that
# skips a level moved up to the level after the one before it. Everything else stays byte for
# byte as the author wrote it, and the written file is read again to prove it.

ATX = re.compile(r"^( {0,3})(#{1,6})(\s+|$)")
EMPHASIS_LINE = re.compile(r"^(\s*)(\*\*|__|\*|_)(.+?)\2(\s*)$")
# A picture written inline, "![alt](path)", or by reference, "![alt][label]" or "![alt]"
INLINE_IMAGE = re.compile(r"!\[((?:\\.|[^\]\\])*)\]\(\s*(<[^>\n]*>|[^\s)]+)")
REFERENCE_IMAGE = re.compile(r"!\[((?:\\.|[^\]\\])*)\](?:\[((?:\\.|[^\]\\])*)\])?(?![(\[:])")
DEFINITION = re.compile(r"^ {0,3}\[((?:\\.|[^\]\\])+)\]:\s*(<[^>\n]*>|\S+)", re.MULTILINE)


@dataclass(frozen=True)
class WrittenMarkdown:
    text: str
    diff: str
    issues: list[Issue]
    operations: list[OutputOperation]


def heading_levels(ir: DocumentIR) -> dict[str, int]:
    # The level each heading ends at: its own, or the one the outline step chose, never more
    # than one below the heading before it
    levels: dict[str, int] = {}
    previous = 0
    for container in ir.containers:
        for element_id in container.element_ids:
            element = ir.elements[element_id]
            if element.semantic_type == "heading":
                level = int(element.attrs.get("level", 1))
            elif element.attrs.get("heading_like") and int(element.attrs.get("outline_level", 0)):
                level = int(element.attrs["outline_level"])
            else:
                continue
            level = min(level, previous + 1) if previous else min(level, 2)
            levels[element_id] = max(1, level)
            previous = levels[element_id]
    return levels


def write_markdown(source: str, ir: DocumentIR) -> WrittenMarkdown:
    lines = source.split("\n")
    operations: list[OutputOperation] = []
    issues: list[Issue] = []
    levels = heading_levels(ir)
    definitions = {
        _label(match.group(1)): _destination(match.group(2))
        for match in DEFINITION.finditer(source)
    }
    for element in ir.elements.values():
        start, end = element.attrs.get("lines", [0, 0])
        if element.id in levels:
            changed = _set_heading(lines, element, levels[element.id])
            if changed:
                operations.append(
                    _operation(element, "set_heading_level", {"level": levels[element.id]})
                )
        elif element.semantic_type == "figure":
            alt = _new_alt(element)
            if alt is None:
                continue
            if _set_alt(lines, start, end, element, alt, ir.main_file, definitions):
                operations.append(_operation(element, "set_alt_text", {"alt": alt}))
            else:
                issues.append(
                    Issue(
                        element_id=element.id,
                        code="tag_marker_missing",
                        severity="error",
                        message=(
                            f"The picture {element.attrs.get('src')} could not be found again "
                            "to write its description."
                        ),
                        details={"line": start + 1},
                    )
                )
    text = "\n".join(lines)
    diff = "".join(
        difflib.unified_diff(
            source.splitlines(keepends=True),
            text.splitlines(keepends=True),
            fromfile="original",
            tofile="updated",
        )
    )
    return WrittenMarkdown(text=text, diff=diff, issues=issues, operations=operations)


def verify_markdown(original: str, updated: str, ir: DocumentIR, main_file: str) -> list[Issue]:
    # Read the written file again: the same blocks with the same words in the same order, only
    # the intended headings and descriptions changed
    before = parse_markdown(original, main_file, set())
    after = parse_markdown(updated, main_file, set())
    levels = heading_levels(ir)
    promoted = {
        ir.elements[e].source.line_start
        for e in levels
        if ir.elements[e].semantic_type != "heading"
    }

    def shape(document: DocumentIR, promote: set[int]) -> list[tuple[str, str]]:
        found = []
        for container in document.containers:
            for element_id in container.element_ids:
                element = document.elements[element_id]
                if element.subtype == "document_outline":
                    continue
                if element.semantic_type == "figure":
                    # The same pictures, in the same places; only their descriptions change, and
                    # an Obsidian picture is now written by its path
                    name = PurePosixPath(unquote(str(element.attrs.get("src", "")))).name
                    found.append(("figure", name.lower()))
                    continue
                kind = element.semantic_type
                if kind == "paragraph" and element.source.line_start in promote:
                    kind = "heading"
                found.append((kind, " ".join(str(element.content.get("text", "")).split())))
        return found

    if shape(before, promoted) == shape(after, set()):
        return []
    return [
        Issue(
            element_id=None,
            code="content_changed",
            severity="veto",
            message="Writing the fixes changed the document's text, so the original was kept.",
            details={},
        )
    ]


def _new_alt(element: Element) -> str | None:
    # The description to write, "" for a picture judged decorative, None to leave it alone
    accessibility = element.accessibility
    if accessibility.locked:
        return None
    if decorative_now(element):
        return ""
    if accessibility.status == "model_generated" and accessibility.alt_text:
        return " ".join(accessibility.alt_text.split())
    return None


def _set_heading(lines: list[str], element: Element, level: int) -> bool:
    start, end = element.attrs["lines"]
    if element.semantic_type == "heading":
        if int(element.attrs.get("level", 1)) == level:
            return False
        if element.attrs.get("setext"):
            # "Title" over "====" becomes "# Title"
            text = " ".join(line.strip() for line in lines[start : end - 1])
            lines[start:end] = [f"{'#' * level} {text}"] + [""] * (end - start - 1)
            return True
        match = ATX.match(lines[start])
        if match is None:
            return False
        lines[start] = f"{match.group(1)}{'#' * level}{match.group(3)}{lines[start][match.end() :]}"
        return True
    # A line used as a heading becomes one: its bold or emphasis marks give way to "#"
    if end - start != 1:
        return False
    match = EMPHASIS_LINE.match(lines[start])
    if match is not None:
        lines[start] = f"{match.group(1)}{'#' * level} {match.group(3).strip()}"
        return True
    indent = lines[start][: len(lines[start]) - len(lines[start].lstrip())]
    lines[start] = f"{indent}{'#' * level} {lines[start].strip()}"
    return True


def _set_alt(
    lines: list[str],
    start: int,
    end: int,
    element: Element,
    alt: str,
    main_file: str,
    definitions: dict[str, str],
) -> bool:
    src = str(element.attrs.get("src", ""))
    occurrence = int(element.attrs.get("occurrence", 0))
    block = "\n".join(lines[start:end])
    syntax = element.attrs.get("syntax")
    if syntax == "html":
        tags = [match for match in HTML_IMG.finditer(block) if _src(match.group(0)) == src]
        if occurrence >= len(tags):
            return False
        match = tags[occurrence]
        block = block[: match.start()] + _with_alt(match.group(0), alt) + block[match.end() :]
    elif syntax == "obsidian":
        # "![[shot.png|300]]" becomes "![description|300](attachments/shot.png)", which
        # Obsidian shows the same way and every other Markdown reader shows too
        asset = element.attrs.get("asset")
        embeds = [
            match
            for match in WIKI.finditer(block)
            if match.group(1) and match.group(2).strip().rstrip("\\").strip() == src
        ]
        if asset is None or occurrence >= len(embeds):
            return False
        match = embeds[occurrence]
        path = _path_from(main_file, str(asset))
        width = element.attrs.get("width")
        words = _escaped(alt) + (f"|{width}" if width else "")
        block = block[: match.start()] + f"![{words}]({path})" + block[match.end() :]
    else:
        found = _markdown_images(block, src, definitions)
        if occurrence >= len(found):
            return False
        at, after, written, kind = found[occurrence]
        _, width = split_alt_size(written)
        words = _escaped(alt) + (f"|{width}" if width is not None else "")
        asset = element.attrs.get("asset")
        if kind == "named":
            # "![label]" and "![label][]" name their reference by the alt text, so the label
            # is kept as its own
            block = block[:at] + f"![{words}][{written}]" + block[after:]
        elif kind == "inline" and asset and resolve(unquote(src), main_file) != asset:
            # A path only Obsidian can follow, found by the picture's name, is written as the
            # path every reader follows
            block = block[:at] + f"![{words}]({_path_from(main_file, str(asset))}" + block[after:]
        else:
            block = block[: at + 2] + words + block[at + 2 + len(written) :]
    lines[start:end] = block.split("\n")
    return True


def _markdown_images(
    block: str, src: str, definitions: dict[str, str]
) -> list[tuple[int, int, str, str]]:
    # Where each picture showing src starts and ends (up to its path), its alt text as
    # written, and how it is written: inline, by reference, or named by its alt text
    wanted = unquote(src)
    found: list[tuple[int, int, str, str]] = []
    for match in INLINE_IMAGE.finditer(block):
        if _destination(match.group(2)) == wanted:
            found.append((match.start(), match.end(), match.group(1), "inline"))
    for match in REFERENCE_IMAGE.finditer(block):
        label = match.group(2)
        if definitions.get(_label(label or match.group(1))) == wanted:
            found.append(
                (match.start(), match.end(), match.group(1), "reference" if label else "named")
            )
    return sorted(found)


def _path_from(main_file: str, asset: str) -> str:
    folder = PurePosixPath(main_file).parent.as_posix()
    return quote(posixpath.relpath(asset, folder or "."), safe="/")


def _destination(written: str) -> str:
    return unquote(written.strip().removeprefix("<").removesuffix(">"))


def _label(label: str) -> str:
    return " ".join(label.split()).casefold()


def _escaped(alt: str) -> str:
    return alt.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")


def _src(tag: str) -> str:
    match = re.search(r'\bsrc\s*=\s*("[^"]*"|\'[^\']*\'|[^\s>]+)', tag, re.IGNORECASE)
    return match.group(1).strip("'\"") if match else ""


def _with_alt(tag: str, alt: str) -> str:
    value = alt.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;")
    existing = re.search(r'\balt\s*=\s*("[^"]*"|\'[^\']*\'|[^\s>]+)', tag, re.IGNORECASE)
    if existing:
        return tag[: existing.start()] + f'alt="{value}"' + tag[existing.end() :]
    return re.sub(r"^<img\b", f'<img alt="{value}"', tag, flags=re.IGNORECASE)


def _operation(element: Element, operation: str, details: dict) -> OutputOperation:
    return OutputOperation(
        output="updated_source",
        operation=operation,
        element_id=element.id,
        source_file=element.source.file,
        details={"line": element.source.line_start, **details},
    )
