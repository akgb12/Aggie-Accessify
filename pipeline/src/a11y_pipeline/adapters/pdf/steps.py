from a11y_pipeline.ir.models import Container, DocumentIR, Element

# A slide that reveals its content in steps is printed as one page per step, each page
# repeating what the steps before it showed. Read page by page, a screen reader would say the
# first point once per step. As the LaTeX route does, what a step repeats is read once, on the
# last step that shows it: on earlier steps it becomes decoration. Each page keeps its title,
# so every page can still be found by it.

# A drawing drawn again on the next step sits within this many points of where it was
SAME_PLACE = 3.0


def drop_step_repeats(ir: DocumentIR, labels: list[str]) -> int:
    # Remove from each page what the next page draws again; returns how many were removed.
    # Pages are steps of one slide when Beamer gives them one page label, or when the next
    # page has the same title and repeats everything this one shows.
    removed = 0
    pages = [container for container in ir.containers if container.rendered_pages]
    for page, later in zip(pages, pages[1:], strict=False):
        number = page.rendered_pages[0]
        same_label = (
            0 < number < len(labels)
            and bool(labels[number - 1])
            and labels[number - 1] == labels[number]
        )
        if not same_label and _title(ir, page) != _title(ir, later):
            continue
        body = [e for e in page.element_ids if e != page.title_element_id]
        repeated = [e for e in body if _drawn_again(ir.elements[e], ir, later)]
        if not repeated or (not same_label and len(repeated) < len(body)):
            continue
        for element_id in repeated:
            element = ir.elements.pop(element_id)
            page.element_ids.remove(element_id)
            page.attrs.setdefault("artifacts", []).extend(element.attrs.get("pieces", []))
        page.attrs["step_repeats"] = len(repeated)
        removed += len(repeated)
    return removed


def _title(ir: DocumentIR, page: Container) -> str:
    if page.title_element_id is None:
        return ""
    return " ".join(str(ir.elements[page.title_element_id].content.get("text", "")).split())


def _drawn_again(element: Element, ir: DocumentIR, later: Container) -> bool:
    text = " ".join(str(element.content.get("text", "")).split())
    for other_id in later.element_ids:
        other = ir.elements[other_id]
        if other.semantic_type != element.semantic_type:
            continue
        if text:
            if text == " ".join(str(other.content.get("text", "")).split()):
                return True
        elif _same_place(element, other):
            return True
    return False


def _same_place(first: Element, second: Element) -> bool:
    a, b = first.render.bbox, second.render.bbox
    if a is None or b is None:
        return False
    return all(abs(x - y) <= SAME_PLACE for x, y in zip(a, b, strict=True))
