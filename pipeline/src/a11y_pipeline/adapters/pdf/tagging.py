from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pikepdf
from pikepdf import Array, Dictionary, Name, Operator, String

from a11y_pipeline.adapters.pdf.content import read_page
from a11y_pipeline.adapters.pdf.fonts import add_unicode_maps
from a11y_pipeline.adapters.pptx.writer import decorative_now
from a11y_pipeline.ir.models import DocumentIR, Element, Issue
from a11y_pipeline.synthesis.plan import OutputOperation

# Tag a PDF without changing how it looks. Every drawn piece is either real content, wrapped in
# marked content whose identifier links it to an element of the structure tree, or decoration,
# wrapped as an artifact so screen readers skip it. Only marking operators are added around
# the existing drawing instructions; nothing drawn is moved, removed or restyled.

# Annotations PDF/UA does not ask to be tagged: form fields are tagged as forms, and pop-ups
# belong to the annotation they open from
UNTAGGED_ANNOTATIONS = {"/Widget", "/PrinterMark", "/Popup", "/TrapNet"}
ROLE_TAGS = {"paragraph": "P", "formula": "Formula", "figure": "Figure"}
# PDF/UA allows heading levels H1 to H6
MAX_HEADING = 6


@dataclass(frozen=True)
class TaggingResult:
    issues: list[Issue]
    operations: list[OutputOperation]


def tag_document(source: Path, ir: DocumentIR, destination: Path) -> TaggingResult:
    # Write a tagged copy of a PDF, structured as the document model says. Tags it already had
    # are replaced, after what they said about its pictures was read into the model.
    issues: list[Issue] = []
    operations: list[OutputOperation] = []
    with pikepdf.open(source) as pdf:
        _strip_structure(pdf)
        builder = _Builder(pdf, ir, issues)
        for number, page in enumerate(pdf.pages, start=1):
            container = builder.container_for(number)
            elements = (
                [ir.elements[element_id] for element_id in container.element_ids]
                if container
                else []
            )
            builder.add_page(number, page, elements)
        builder.finish()
        _set_metadata(pdf, ir, operations)
        _tidy(pdf)
        mapped = add_unicode_maps(pdf)
        if mapped:
            operations.append(
                OutputOperation(
                    output="tagged_pdf",
                    operation="map_font_text",
                    details={"fonts": mapped},
                )
            )
        destination.parent.mkdir(parents=True, exist_ok=True)
        pdf.save(destination)
    operations.append(
        OutputOperation(
            output="tagged_pdf",
            operation="tag_structure",
            details={"elements": builder.count, "artifacts": builder.artifacts},
        )
    )
    return TaggingResult(issues=issues, operations=operations)


class _Builder:
    def __init__(self, pdf: pikepdf.Pdf, ir: DocumentIR, issues: list[Issue]) -> None:
        self.pdf = pdf
        self.ir = ir
        self.issues = issues
        self.root = pdf.make_indirect(Dictionary(Type=Name.StructTreeRoot))
        self.document = pdf.make_indirect(
            Dictionary(Type=Name.StructElem, S=Name.Document, P=self.root, K=Array())
        )
        self.root.K = Array([self.document])
        self.parent_tree: list[tuple[int, Any]] = []
        self.next_key = 0
        self.count = 0
        self.artifacts = 0
        self.by_page = {
            page: container for container in ir.containers for page in container.rendered_pages[:1]
        }

    def container_for(self, number: int) -> Any:
        return self.by_page.get(number)

    def add_page(self, number: int, page: pikepdf.Page, elements: list[Element]) -> None:
        # Link each element's pieces to a structure element, in reading order, and rewrite the
        # page's content with every piece marked
        parents: list[Any] = []
        owner: dict[int, tuple[str, int]] = {}
        # Runs split between table cells: piece -> (first string, last string, tag, id)
        parts: dict[int, list[tuple[int, int, str, int]]] = {}
        page_key = self.next_key
        self.next_key += 1
        lists: dict[str, list[Any]] = {}
        for element in elements:
            pieces = [int(index) for index in element.attrs.get("pieces", [])]
            if not pieces:
                continue
            if element.semantic_type == "figure" and _decorative(element):
                continue
            if element.attrs.get("artifact"):
                # Text the review found to carry nothing, such as a page number
                continue
            if element.semantic_type == "table" and element.attrs.get("cells"):
                self._table(element, page, owner, parts, parents)
                continue
            if element.semantic_type == "list_item":
                # An item's words are its list body's own content
                node = self._list_body(element, page, lists)
                self.count += 1
            else:
                node = self._node(element, self.document, page)
            for index in sorted(pieces):
                if index in owner:
                    continue
                owner[index] = (str(node.S), len(parents))
                node.K.append(len(parents))
                parents.append(node)
        self._links(page)
        page.obj.StructParents = page_key
        self.parent_tree.append((page_key, Array(parents)))
        self._mark_content(page, owner, parts)

    def _table(
        self,
        element: Element,
        page: pikepdf.Page,
        owner: dict[int, tuple[str, int]],
        parts: dict[int, list[tuple[int, int, str, int]]],
        parents: list[Any],
    ) -> None:
        # Rows of header and data cells; a header cell names the column below it
        table = self._struct("Table", self.document, page)
        header_rows = int(element.attrs.get("header_rows", 0))
        for number, row in enumerate(element.attrs["cells"]):
            line = self._struct("TR", table, page)
            for cell in row:
                role = "TH" if number < header_rows else "TD"
                node = self._struct(role, line, page)
                if role == "TH":
                    node.A = Dictionary(O=Name.Table, Scope=Name.Column)
                for piece, first, last in cell:
                    if first == 0 and last == -1:
                        if piece in owner or piece in parts:
                            continue
                        owner[piece] = ("/" + role, len(parents))
                    elif piece not in owner:
                        parts.setdefault(piece, []).append((first, last, "/" + role, len(parents)))
                    else:
                        continue
                    node.K.append(len(parents))
                    parents.append(node)
        self.count += 1

    def _node(self, element: Element, parent: Any, page: pikepdf.Page) -> Any:
        role = ROLE_TAGS.get(element.semantic_type, "P")
        if element.semantic_type == "heading":
            level = min(max(int(element.attrs.get("level", 1)), 1), MAX_HEADING)
            role = f"H{level}"
        node = self._struct(role, parent, page)
        if element.semantic_type == "figure":
            node.Alt = String(self._figure_alt(element))
            if element.render.bbox is not None:
                node.A = Dictionary(O=Name.Layout, BBox=Array(list(element.render.bbox)))
        elif element.semantic_type == "formula":
            node.Alt = String(_formula_alt(element))
            if not (element.accessibility.alt_text or "").strip():
                self.issues.append(
                    Issue(
                        element_id=element.id,
                        code="formula_read_as_stored",
                        severity="warning",
                        message="Formula is read from the text the PDF stores for it",
                        details={"status": element.accessibility.status},
                    )
                )
        self.count += 1
        return node

    def _list_body(self, element: Element, page: pikepdf.Page, lists: dict[str, list[Any]]):
        # Items of one list share an L; a deeper item nests an L inside the item above it
        list_id = str(element.attrs.get("list_id") or element.id)
        level = max(int(element.attrs.get("level", 1)), 1)
        stack = lists.setdefault(list_id, [])
        while len(stack) > level:
            stack.pop()
        while len(stack) < level:
            # A nested list belongs in the body of the item above it
            holder = self.document
            if stack:
                items = list(stack[-1].K)
                holder = items[-1].K[-1] if items else stack[-1]
            stack.append(self._struct("L", holder, page))
        item = self._struct("LI", stack[-1], page)
        return self._struct("LBody", item, page)

    def _struct(self, role: str, parent: Any, page: pikepdf.Page) -> Any:
        node = self.pdf.make_indirect(
            Dictionary(Type=Name.StructElem, S=Name("/" + role), P=parent, Pg=page.obj, K=Array())
        )
        parent.K.append(node)
        return node

    def _links(self, page: pikepdf.Page) -> None:
        # Every link is reachable from the structure, with a description of where it goes;
        # every other visible annotation, such as a comment, is too, under an Annot
        for annotation in page.obj.get("/Annots", []):
            if not isinstance(annotation, Dictionary):
                continue
            subtype = str(annotation.get("/Subtype", ""))
            if subtype != "/Link":
                if subtype not in UNTAGGED_ANNOTATIONS and not _hidden(annotation):
                    self._annotation(annotation, page)
                continue
            link = self._struct("Link", self.document, page)
            link.K = Array([Dictionary(Type=Name.OBJR, Obj=annotation, Pg=page.obj)])
            action = annotation.get("/A")
            target = str(action.get("/URI", "")) if isinstance(action, Dictionary) else ""
            if not str(annotation.get("/Contents", "")).strip():
                annotation.Contents = String(target or "Link to another place in this document")
            annotation.StructParent = self.next_key
            self.parent_tree.append((self.next_key, link))
            self.next_key += 1
        page.obj.Tabs = Name.S

    def _annotation(self, annotation: Dictionary, page: pikepdf.Page) -> None:
        node = self._struct("Annot", self.document, page)
        node.K = Array([Dictionary(Type=Name.OBJR, Obj=annotation, Pg=page.obj)])
        if not str(annotation.get("/Contents", "")).strip():
            kind = str(annotation.get("/Subtype", "/Annotation"))[1:]
            annotation.Contents = String(f"{kind} annotation")
        annotation.StructParent = self.next_key
        self.parent_tree.append((self.next_key, node))
        self.next_key += 1

    def _mark_content(
        self,
        page: pikepdf.Page,
        owner: dict[int, tuple[str, int]],
        parts: dict[int, list[tuple[int, int, str, int]]],
    ) -> None:
        # Wrap each piece in marked content: its element's tag and identifier, or an artifact.
        # A run split between table cells becomes one TJ per cell, each wrapped as its cell;
        # TJ moves on from where the last string ended, so the page draws exactly as before.
        instructions = list(pikepdf.parse_content_stream(page))
        before: dict[int, list[Any]] = {}
        after: dict[int, list[Any]] = {}
        replaced: dict[int, list[Any]] = {}
        for piece in read_page(page).pieces:
            split = _split_run(instructions, piece.start, piece.end, parts.get(piece.index))
            if split is not None:
                replaced[piece.start] = split
                continue
            if piece.index not in owner and piece.index in parts:
                first = min(parts[piece.index])
                owner[piece.index] = (first[2], first[3])
            if piece.index in owner:
                tag, mcid = owner[piece.index]
                opening = pikepdf.ContentStreamInstruction(
                    [Name(tag), Dictionary(MCID=mcid)], pikepdf.Operator("BDC")
                )
            else:
                opening = pikepdf.ContentStreamInstruction([Name.Artifact], pikepdf.Operator("BMC"))
                self.artifacts += 1
            before.setdefault(piece.start, []).append(opening)
            after.setdefault(piece.end, []).insert(
                0, pikepdf.ContentStreamInstruction([], pikepdf.Operator("EMC"))
            )
        rewritten: list[Any] = []
        for index, instruction in enumerate(instructions):
            rewritten.extend(before.get(index, []))
            rewritten.extend(replaced.get(index, [instruction]))
            rewritten.extend(after.get(index, []))
        page.Contents = self.pdf.make_stream(pikepdf.unparse_content_stream(rewritten))

    def _figure_alt(self, element: Element) -> str:
        alt = " ".join((element.accessibility.alt_text or "").split())
        extended = " ".join((element.accessibility.extended_description or "").split())
        if alt:
            return f"{alt} {extended}".strip()
        # PDF/UA requires a description; the missing one is reported, not invented
        self.issues.append(
            Issue(
                element_id=element.id,
                code="alt_missing",
                severity="error",
                message="Figure was tagged without a description",
                details={"status": element.accessibility.status},
            )
        )
        labels = ", ".join(str(label) for label in element.attrs.get("labels", []))
        page = element.render.pages[0] if element.render.pages else 0
        return f"Figure on page {page}" + (f" labelled {labels}" if labels else "")

    def finish(self) -> None:
        tree = pikepdf.NumberTree.new(self.pdf)
        for key, value in self.parent_tree:
            tree[key] = value
        self.root.ParentTree = tree.obj
        self.root.ParentTreeNextKey = self.next_key
        self.pdf.Root.StructTreeRoot = self.root


def _tidy(pdf: pikepdf.Pdf) -> None:
    # Small repairs PDF/UA asks for that change nothing drawn: each optional content setting
    # has a name, and a font's list of the characters it holds, which PDF 2.0 retired and
    # which is often out of date, is dropped
    settings = pdf.Root.get("/OCProperties")
    if isinstance(settings, Dictionary):
        configs = [settings.get("/D"), *settings.get("/Configs", Array())]
        for number, config in enumerate(configs, start=1):
            if isinstance(config, Dictionary) and not str(config.get("/Name", "")).strip():
                config.Name = String("Default" if number == 1 else f"Setting {number}")
    for item in pdf.objects:
        if isinstance(item, Dictionary) and item.get("/Type") == Name.FontDescriptor:
            if "/CIDSet" in item:
                del item["/CIDSet"]


def _strip_structure(pdf: pikepdf.Pdf) -> None:
    # Old tags give way to the rebuilt ones: the old marks around drawn content are removed,
    # except those that switch optional content on and off, which change what is shown
    if "/StructTreeRoot" in pdf.Root:
        del pdf.Root["/StructTreeRoot"]
    forms: set[tuple[int, int]] = set()
    for page in pdf.pages:
        if "/StructParents" in page.obj:
            del page.obj["/StructParents"]
        for annotation in page.obj.get("/Annots", []):
            if isinstance(annotation, Dictionary) and "/StructParent" in annotation:
                del annotation["/StructParent"]
        instructions = _without_marks(pikepdf.parse_content_stream(page))
        page.Contents = pdf.make_stream(pikepdf.unparse_content_stream(instructions))
        _strip_forms(page.obj.get("/Resources"), forms)


def _strip_forms(resources: Any, seen: set[tuple[int, int]]) -> None:
    if not isinstance(resources, Dictionary):
        return
    for xobject in resources.get("/XObject", Dictionary()).values():
        if str(xobject.get("/Subtype", "")) != "/Form" or xobject.objgen in seen:
            continue
        seen.add(xobject.objgen)
        if "/StructParents" in xobject:
            del xobject["/StructParents"]
        instructions = _without_marks(pikepdf.parse_content_stream(xobject))
        xobject.write(pikepdf.unparse_content_stream(instructions))
        _strip_forms(xobject.get("/Resources"), seen)


def _without_marks(instructions: Any) -> list[Any]:
    kept: list[Any] = []
    opened: list[bool] = []
    for instruction in instructions:
        operator = str(instruction.operator)
        if operator in {"BDC", "BMC"}:
            keep = bool(instruction.operands) and str(instruction.operands[0]) == "/OC"
            opened.append(keep)
            if keep:
                kept.append(instruction)
        elif operator == "EMC":
            if opened.pop() if opened else True:
                kept.append(instruction)
        else:
            kept.append(instruction)
    return kept


def _split_run(
    instructions: list[Any], start: int, end: int, parts: list[tuple[int, int, str, int]] | None
) -> list[Any] | None:
    # The TJ at start rewritten as one marked TJ per part, when the parts cover its array
    # from first string to last without a gap; None leaves it whole
    if not parts or start != end or str(instructions[start].operator) != "TJ":
        return None
    array = list(instructions[start].operands[0])
    ordered = sorted(parts)
    expected = 0
    for first, last, _, _ in ordered:
        if first != expected:
            return None
        expected = len(array) if last == -1 else last + 1
    if expected != len(array):
        return None
    rewritten: list[Any] = []
    for first, last, tag, mcid in ordered:
        piece = array[first : len(array) if last == -1 else last + 1]
        rewritten += [
            pikepdf.ContentStreamInstruction([Name(tag), Dictionary(MCID=mcid)], Operator("BDC")),
            pikepdf.ContentStreamInstruction([Array(piece)], Operator("TJ")),
            pikepdf.ContentStreamInstruction([], Operator("EMC")),
        ]
    return rewritten


def _hidden(annotation: Dictionary) -> bool:
    return bool(int(annotation.get("/F", 0)) & 2)


def _decorative(element: Element) -> bool:
    return element.accessibility.decorative or decorative_now(element)


def _formula_alt(element: Element) -> str:
    alt = " ".join((element.accessibility.alt_text or "").split())
    return alt or " ".join(str(element.content.get("text", "")).split()) or "Formula"


def _set_metadata(pdf: pikepdf.Pdf, ir: DocumentIR, operations: list[OutputOperation]) -> None:
    # A title shown in the window, the document language, and the PDF/UA identification
    title = ir.metadata.get("title", "").strip() or ir.metadata.get("title_proposed", "").strip()
    title = title or Path(ir.main_file).stem
    language = ir.metadata.get("language", "").strip() or "en-US"
    pdf.Root.MarkInfo = Dictionary(Marked=True)
    pdf.Root.Lang = String(language)
    preferences = pdf.Root.get("/ViewerPreferences")
    if not isinstance(preferences, Dictionary):
        preferences = Dictionary()
    preferences.DisplayDocTitle = True
    pdf.Root.ViewerPreferences = preferences
    pdf.docinfo["/Title"] = String(title)
    with pdf.open_metadata(set_pikepdf_as_editor=False) as metadata:
        metadata["dc:title"] = title
        metadata["pdfuaid:part"] = "1"
    operations.append(
        OutputOperation(
            output="tagged_pdf",
            operation="set_document_metadata",
            details={"title": title, "language": language},
        )
    )
