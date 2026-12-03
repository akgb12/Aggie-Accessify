import codecs
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser

# A web page read the way a browser forgives it, keeping where each tag stands in the file, so
# a fix is written into exactly that tag and every other byte stays as the author typed it.
# Browsers close many elements without an end tag (a paragraph at the next block, an item at
# the next item, a cell at the next cell); the common rules are followed here.

VOID = {
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param",
    "source", "track", "wbr", "keygen",
}  # fmt: skip
# Elements whose start closes an open paragraph
CLOSES_PARAGRAPH = {
    "address", "article", "aside", "blockquote", "center", "details", "dialog", "dir", "div",
    "dl", "fieldset", "figcaption", "figure", "footer", "form", "h1", "h2", "h3", "h4", "h5",
    "h6", "header", "hgroup", "hr", "main", "menu", "nav", "ol", "p", "pre", "section",
    "summary", "table", "ul", "li", "dd", "dt",
}  # fmt: skip
# Elements an implied end does not reach past
SCOPE = {"html", "table", "td", "th", "caption", "button", "object", "marquee", "template"}
HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
# Start tags that close the nearest open element named first, passing over what is inside
# it, but never past the second set: a row closes the row before it with its cells
FAMILIES: dict[str, tuple[set[str], set[str]]] = {
    "li": ({"li"}, {"ul", "ol", "menu", "dir"}),
    "dt": ({"dt", "dd"}, {"dl"}),
    "dd": ({"dt", "dd"}, {"dl"}),
    "tr": ({"tr"}, {"table", "thead", "tbody", "tfoot"}),
    "td": ({"td", "th"}, {"tr", "table"}),
    "th": ({"td", "th"}, {"tr", "table"}),
    "thead": ({"thead", "tbody", "tfoot"}, {"table"}),
    "tbody": ({"thead", "tbody", "tfoot"}, {"table"}),
    "tfoot": ({"thead", "tbody", "tfoot"}, {"table"}),
    "option": ({"option"}, {"select", "datalist", "optgroup"}),
    "optgroup": ({"optgroup"}, {"select"}),
}
# Inside these, "<x/>" closes the element, as in XML
FOREIGN = {"svg", "math"}
ATTRIBUTE = re.compile(
    r"""([^\s"'>/=]+)(?:\s*=\s*("[^"]*"|'[^']*'|[^\s"'=<>`]+))?""",
)
CHARSET = re.compile(rb"""<meta[^>]+charset\s*=\s*["']?\s*([\w-]+)""", re.IGNORECASE)


@dataclass(eq=False)
class Text:
    text: str
    parent: "Node | None" = None


@dataclass(eq=False)
class Node:
    tag: str
    attrs: dict[str, str]
    # Where the start tag stands in the source, and where it ends; -1 for the document
    start: int = -1
    start_end: int = -1
    # Where the end tag stands, when there is one
    end: int | None = None
    end_end: int | None = None
    parent: "Node | None" = None
    children: list["Node | Text"] = field(default_factory=list)
    # The element's place in document order, the same each time the same source is read
    index: int = -1

    def elements(self) -> list["Node"]:
        return [child for child in self.children if isinstance(child, Node)]

    def walk(self):
        # This element and every element inside it, in document order
        yield self
        for child in self.children:
            if isinstance(child, Node):
                yield from child.walk()

    def text(self) -> str:
        # Every character of text inside, as a browser lays it out without styles
        parts: list[str] = []
        for child in self.children:
            if isinstance(child, Text):
                parts.append(child.text)
            elif child.tag not in {"script", "style", "template"}:
                parts.append(child.text())
        return "".join(parts)

    def words(self) -> str:
        return " ".join(self.text().split())

    def ancestors(self):
        node = self.parent
        while node is not None:
            yield node
            node = node.parent

    def find(self, tag: str) -> "Node | None":
        return next((node for node in self.walk() if node.tag == tag), None)


@dataclass
class Page:
    source: str
    root: Node
    nodes: list[Node]
    doctype: str | None
    # Where the doctype ends, so a tag added at the top goes after it
    doctype_end: int

    def first(self, tag: str) -> Node | None:
        return next((node for node in self.nodes if node.tag == tag), None)

    def body(self) -> Node:
        # The body element, or the whole document when the page has no body tag
        return self.first("body") or self.root


class _Reader(HTMLParser):
    def __init__(self, source: str) -> None:
        super().__init__(convert_charrefs=True)
        self.source = source
        self.line_starts = [0]
        for match in re.finditer("\n", source):
            self.line_starts.append(match.end())
        self.root = Node(tag="#document", attrs={})
        self.open: list[Node] = [self.root]
        self.nodes: list[Node] = []
        self.doctype: str | None = None
        self.doctype_end = 0

    def _at(self) -> int:
        line, column = self.getpos()
        return self.line_starts[line - 1] + column

    def handle_decl(self, decl: str) -> None:
        if decl.lower().startswith("doctype") and self.doctype is None:
            self.doctype = decl
            self.doctype_end = self.source.index(">", self._at()) + 1

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._start(tag, attrs, closed=False)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        # "<br/>" is a void element; "<div/>" opens a div, as browsers read it, except inside
        # SVG and MathML, where it is closed at once
        foreign = any(node.tag in FOREIGN for node in self.open)
        self._start(tag, attrs, closed=foreign or tag in VOID)

    def _start(self, tag: str, attrs: list[tuple[str, str | None]], closed: bool) -> None:
        start = self._at()
        raw = self.get_starttag_text() or ""
        self._imply_ends(tag)
        values: dict[str, str] = {}
        for name, value in attrs:
            # The first of two attributes with one name is the one a browser keeps
            values.setdefault(name.lower(), value if value is not None else "")
        node = Node(
            tag=tag,
            attrs=values,
            start=start,
            start_end=start + len(raw),
            parent=self.open[-1],
            index=len(self.nodes),
        )
        self.open[-1].children.append(node)
        self.nodes.append(node)
        if closed or tag in VOID:
            return
        self.open.append(node)

    def _imply_ends(self, tag: str) -> None:
        if tag in CLOSES_PARAGRAPH:
            self._close_in_scope({"p"}, SCOPE)
        if tag in HEADINGS and self.open[-1].tag in HEADINGS:
            self.open.pop()
        family = FAMILIES.get(tag)
        if family is not None:
            self._close_in_scope(family[0], family[1] | {"html", "template"})

    def _close_in_scope(self, names: set[str], boundary: set[str]) -> None:
        for depth in range(len(self.open) - 1, 0, -1):
            node = self.open[depth]
            if node.tag in names:
                del self.open[depth:]
                return
            if node.tag in boundary:
                return

    def handle_endtag(self, tag: str) -> None:
        start = self._at()
        close = self.source.find(">", start)
        end = close + 1 if close >= 0 else len(self.source)
        for depth in range(len(self.open) - 1, 0, -1):
            node = self.open[depth]
            if node.tag == tag:
                node.end, node.end_end = start, end
                del self.open[depth:]
                return
            if node.tag in SCOPE and tag not in SCOPE:
                # An end tag with nothing of its kind open in reach is ignored, as browsers do
                return

    def handle_data(self, data: str) -> None:
        self.open[-1].children.append(Text(text=data, parent=self.open[-1]))


def read_page(source: str) -> Page:
    reader = _Reader(source)
    reader.feed(source)
    reader.close()
    return Page(
        source=source,
        root=reader.root,
        nodes=reader.nodes,
        doctype=reader.doctype,
        doctype_end=reader.doctype_end,
    )


def start_tag_attributes(page: Page, node: Node) -> list[tuple[str, int, int]]:
    # Each attribute written in the start tag: its name, and where the whole "name=value"
    # starts and ends in the source
    raw = page.source[node.start : node.start_end]
    head = re.match(r"<[^\s/>]+", raw)
    found: list[tuple[str, int, int]] = []
    if head is None:
        return found
    for match in ATTRIBUTE.finditer(raw, head.end()):
        if match.group(1) == "/" or match.group(1).startswith("/"):
            continue
        found.append((match.group(1).lower(), node.start + match.start(), node.start + match.end()))
    return found


@dataclass(frozen=True)
class DecodedPage:
    text: str
    encoding: str


def decode_page(data: bytes) -> DecodedPage | None:
    # A page's bytes as text, in the encoding it says it is in. Line endings are kept, so the
    # page is written back exactly as it was. None when the bytes are not text.
    for bom, name in (
        (codecs.BOM_UTF8, "utf-8-sig"),
        (codecs.BOM_UTF16_LE, "utf-16"),
        (codecs.BOM_UTF16_BE, "utf-16"),
    ):
        if data.startswith(bom):
            try:
                return DecodedPage(data.decode(name), name)
            except UnicodeDecodeError:
                return None
    if b"\x00" in data[:65536]:
        return None
    declared = CHARSET.search(data[:4096])
    names = ["utf-8"]
    if declared is not None:
        name = declared.group(1).decode("ascii", "replace").lower()
        try:
            names.insert(0, codecs.lookup(name).name)
        except LookupError:
            pass
    for name in [*names, "cp1252", "latin-1"]:
        try:
            return DecodedPage(data.decode(name), name)
        except UnicodeDecodeError:
            continue
    return None


def encode_page(text: str, encoding: str) -> bytes:
    # A character the page's encoding has no byte for is written as a character reference,
    # which means the same thing in text and in attribute values
    return text.encode(encoding, errors="xmlcharrefreplace")
