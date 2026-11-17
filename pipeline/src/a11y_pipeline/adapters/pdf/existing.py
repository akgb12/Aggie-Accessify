from typing import Any

import pikepdf

from a11y_pipeline.adapters.pdf.content import Bbox, PageContent
from a11y_pipeline.adapters.pptx.parser import is_junk_alt
from a11y_pipeline.ir.models import DocumentIR

# What a PDF that is already tagged says about its pictures: the descriptions its figures
# carry, and which drawn pieces it marks as decoration. Its tags are rebuilt, but these are the
# author's (or an earlier run's) decisions, so they are kept.

# A described figure and one of ours are the same when this much of the smaller one overlaps
SAME_FIGURE_OVERLAP = 0.5
# A picture smaller than this share of the page, or at least the larger share, is decoration
# when a tagged file says so
ORNAMENT_SHARE = 0.05
BACKGROUND_SHARE = 0.85


def existing_descriptions(
    pdf: pikepdf.Pdf, pages: list[PageContent]
) -> dict[int, list[tuple[Bbox, str]]]:
    # Each tagged figure's description and where its content is drawn, by page number
    tree = pdf.Root.get("/StructTreeRoot")
    if tree is None:
        return {}
    numbers = {page.obj.objgen: number for number, page in enumerate(pdf.pages, start=1)}
    found: dict[int, list[tuple[Bbox, str]]] = {}
    for node, page in _elements(tree):
        if str(node.get("/S", "")) != "/Figure":
            continue
        alt = " ".join(str(node.get("/Alt", "")).split())
        if not alt:
            continue
        boxes: dict[int, list[Bbox]] = {}
        for page_key, mcid in _marked(node, page):
            number = numbers.get(page_key)
            if number is None:
                continue
            for piece in pages[number - 1].pieces:
                if piece.mcid == mcid and piece.bbox is not None:
                    boxes.setdefault(number, []).append(piece.bbox)
        for number, drawn in boxes.items():
            box = (
                min(b[0] for b in drawn),
                min(b[1] for b in drawn),
                max(b[2] for b in drawn),
                max(b[3] for b in drawn),
            )
            found.setdefault(number, []).append((box, alt))
    return found


def keep_existing(
    ir: DocumentIR, pages: list[PageContent], described: dict[int, list[tuple[Bbox, str]]]
) -> None:
    # A figure drawn only as decoration stays decorative; one the file already describes keeps
    # its description, as the author's
    for element in ir.elements.values():
        if element.semantic_type != "figure" or not element.render.pages:
            continue
        number = element.render.pages[0]
        by_index = {piece.index: piece for piece in pages[number - 1].pieces}
        drawn = [
            by_index[index]
            for index in element.attrs.get("pieces", [])
            if index in by_index and by_index[index].kind != "text"
        ]
        if drawn and all(piece.tag == "/Artifact" for piece in drawn):
            if _ornament_sized(element.render.bbox, pages[number - 1].page_box):
                element.accessibility.decorative = True
                element.accessibility.status = "done"
                element.accessibility.locked = True
                continue
            # A large picture marked as decoration was often marked so by a tool, not a
            # person; it is described, and the description step can still call it decorative
            element.attrs["was_marked_decorative"] = True
        if element.render.bbox is None:
            continue
        match = next(
            (
                alt
                for box, alt in described.get(number, [])
                if _overlap(box, element.render.bbox) >= SAME_FIGURE_OVERLAP
            ),
            None,
        )
        if match is None:
            continue
        element.attrs["existing_alt"] = match
        if is_junk_alt(match):
            continue
        element.accessibility.alt_text = match
        element.accessibility.status = "done"
        element.accessibility.locked = True


def _ornament_sized(box: Bbox | None, page_box: Bbox) -> bool:
    # Small marks and full-page backgrounds are decoration whoever tagged them
    if box is None:
        return True
    page = max(1.0, (page_box[2] - page_box[0]) * (page_box[3] - page_box[1]))
    share = (box[2] - box[0]) * (box[3] - box[1]) / page
    return share < ORNAMENT_SHARE or share >= BACKGROUND_SHARE


def _overlap(first: Bbox, second: Bbox) -> float:
    width = min(first[2], second[2]) - max(first[0], second[0])
    height = min(first[3], second[3]) - max(first[1], second[1])
    if width <= 0 or height <= 0:
        return 0.0
    smaller = min(
        (first[2] - first[0]) * (first[3] - first[1]),
        (second[2] - second[0]) * (second[3] - second[1]),
    )
    return width * height / smaller if smaller > 0 else 0.0


def _elements(tree: Any):
    stack = [(tree, None)]
    seen = 0
    while stack and seen < 200_000:
        node, page = stack.pop()
        seen += 1
        if not isinstance(node, pikepdf.Dictionary):
            continue
        page = node.get("/Pg", page)
        if "/S" in node:
            yield node, page
        kids = node.get("/K")
        items = (
            list(kids) if isinstance(kids, pikepdf.Array) else [kids] if kids is not None else []
        )
        for kid in reversed(items):
            if isinstance(kid, pikepdf.Dictionary) and "/S" in kid:
                stack.append((kid, page))


def _marked(node: Any, page: Any) -> list[tuple[Any, int]]:
    # The marked content an element covers, its own and its descendants', as (page, id)
    found: list[tuple[Any, int]] = []
    stack = [(node, page)]
    while stack:
        current, current_page = stack.pop()
        current_page = current.get("/Pg", current_page)
        kids = current.get("/K")
        items = (
            list(kids) if isinstance(kids, pikepdf.Array) else [kids] if kids is not None else []
        )
        for kid in items:
            if isinstance(kid, int) or (
                isinstance(kid, pikepdf.Object) and kid._type_code == pikepdf.ObjectType.integer
            ):
                if current_page is not None:
                    found.append((current_page.objgen, int(kid)))
            elif isinstance(kid, pikepdf.Dictionary):
                if str(kid.get("/Type", "")) == "/MCR":
                    target = kid.get("/Pg", current_page)
                    if target is not None and "/MCID" in kid:
                        found.append((target.objgen, int(kid.MCID)))
                elif "/S" in kid:
                    stack.append((kid, current_page))
    return found
