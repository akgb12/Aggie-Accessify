from a11y_pipeline.adapters.pdf.content import PageContent
from a11y_pipeline.adapters.pdf.layout import Block, DocumentLayout
from a11y_pipeline.ir.ids import IdAllocator, container_id, fingerprint_source
from a11y_pipeline.ir.models import (
    Accessibility,
    Classification,
    Container,
    DocumentIR,
    Element,
    RenderRef,
    SemanticType,
    SourceRef,
)

# The layout of a PDF as the document model every format shares. Each element keeps the page
# pieces it was read from, so the tagged PDF can mark exactly those pieces.

SEMANTIC: dict[str, SemanticType] = {
    "heading": "heading",
    "paragraph": "paragraph",
    "list_item": "list_item",
    "figure": "figure",
    "formula": "formula",
    "table": "table",
}


def build_document(
    layout: DocumentLayout,
    pages: list[PageContent],
    main_file: str,
    document_id: str,
    metadata: dict[str, str],
) -> DocumentIR:
    allocator = IdAllocator()
    elements: dict[str, Element] = {}
    containers: list[Container] = []
    for page_layout, page in zip(layout.pages, pages, strict=True):
        number = page_layout.number
        cid = container_id(number)
        container = Container(
            id=cid,
            kind="slide" if layout.slides else "page",
            rendered_pages=[number],
            attrs={
                "artifacts": page_layout.artifacts,
                "order_decision": page_layout.order_decision,
                "review_reasons": page_layout.review_reasons,
            },
        )
        kinds = {piece.index: piece.kind for piece in page.pieces}
        for block in page_layout.blocks:
            element = _element(block, cid, number, main_file, allocator, kinds)
            elements[element.id] = element
            container.element_ids.append(element.id)
            if block.id == page_layout.title_id:
                container.title_element_id = element.id
        containers.append(container)
    headings = [
        element.content.get("text", "")
        for element in elements.values()
        if element.semantic_type == "heading" and element.attrs.get("level") == 1
    ]
    proposed = {"title_proposed": " ".join(str(headings[0]).split())} if headings else {}
    return DocumentIR(
        document_id=document_id,
        source_format="pdf",
        main_file=main_file,
        metadata={**metadata, **proposed, "page_count": str(len(pages))},
        containers=containers,
        elements=elements,
    )


def _element(
    block: Block,
    cid: str,
    number: int,
    main_file: str,
    allocator: IdAllocator,
    kinds: dict[int, str],
) -> Element:
    semantic = SEMANTIC[block.role]
    element_id = allocator.allocate(cid, semantic)
    attrs: dict[str, object] = {
        "page": number,
        "pieces": block.pieces,
        "layout_id": block.id,
        "font_size": round(block.font_size, 2),
    }
    content: dict[str, object] = {}
    accessibility = Accessibility()
    subtype = None
    if block.role == "figure":
        pictures = any(kinds.get(index) in {"image", "form"} for index in block.pieces)
        subtype = "image" if pictures else "diagram"
        attrs["contains_picture"] = pictures
        if block.labels:
            attrs["labels"] = block.labels
        accessibility = Accessibility(status="needs_description")
    else:
        content["text"] = block.text
        if block.role == "heading":
            attrs["level"] = block.level
            accessibility = Accessibility(role=f"H{block.level}")
        elif block.role == "list_item":
            attrs["list_id"] = block.list_id
            attrs["level"] = block.level
        elif block.role == "table":
            # Each cell's runs of text, as (piece, first string, last string) of a TJ array
            attrs["cells"] = [[[list(ref) for ref in cell] for cell in row] for row in block.cells]
            attrs["header_rows"] = block.header_rows
        elif block.role == "formula":
            # The stored text has a formula's symbols out of order; it is read from its picture
            accessibility = Accessibility(status="needs_description")
    return Element(
        id=element_id,
        semantic_type=semantic,
        subtype=subtype,
        content=content,
        attrs=attrs,
        fingerprint=fingerprint_source(f"{block.role}|{number}|{block.text}|{block.pieces}"),
        source=SourceRef(
            file=main_file,
            line_start=number,
            line_end=number,
            char_start=min(block.pieces),
            char_end=max(block.pieces),
            native_type=f"pdf_{block.role}",
        ),
        render=RenderRef(
            pages=[number], bbox=block.bbox, mapping_method="geometry", confidence=1.0
        ),
        classification=Classification(method="deterministic", confidence=1.0),
        accessibility=accessibility,
    )
