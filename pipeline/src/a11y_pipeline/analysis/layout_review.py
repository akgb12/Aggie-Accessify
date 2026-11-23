import io
from collections import Counter
from pathlib import Path
from typing import Any, Literal

from PIL import Image, ImageDraw

from a11y_pipeline.capabilities.base import LayoutReviewInput, LayoutReviewOutput
from a11y_pipeline.ir.models import Container, DocumentIR, Element, Issue
from a11y_pipeline.render.crop import page_box_points, pdf_bbox_to_pixels
from a11y_pipeline.render.pages import render_page

# The layout rules read a page from where things are drawn; a vision model reads it from how
# it looks. Each of the model's answers is one decision compared with the rules' answer. When
# they differ, the rules keep the facts they read from the file (which text exists, where and
# how large) and the model decides meaning (what is decorative, what is a heading or a list,
# which figures are one, which column comes first). An answer that cannot be applied is left
# for a person to check. Every decision and its outcome is kept on the page, so a run can say
# how often the two agreed.

Outcome = Literal["agreed", "model_applied", "code_kept", "sent_to_review"]
REVIEW_DPI = 100
# Text a model calls decorative is only hidden when it is this short, such as a page number
DECORATIVE_TEXT_WORDS = 5
# Roles that tag the same way are the same answer
SAME_TAGGING = {"caption": "paragraph"}
TEXT_ROLES = {"title", "heading", "paragraph", "list_item", "formula"}


def pages_to_review(ir: DocumentIR, effort: str) -> list[Container]:
    # High effort reviews every page; medium only the pages the rules were unsure about
    pages = [container for container in ir.containers if container.element_ids]
    if effort == "high":
        return pages
    if effort == "medium":
        return [page for page in pages if page.attrs.get("review_reasons")]
    return []


def review_input(ir: DocumentIR, container: Container, pdf: Path, work: Path) -> LayoutReviewInput:
    # The page drawn with each block's number, and what the rules said about each block
    number = container.rendered_pages[0]
    image_path = work / f"review_page_{number}.png"
    render_page(pdf, number, image_path, REVIEW_DPI)
    page_box = page_box_points(pdf, number)
    with Image.open(image_path) as rendered:
        image = rendered.convert("RGB")
    draw = ImageDraw.Draw(image)
    blocks: list[dict[str, Any]] = []
    for position, element_id in enumerate(container.element_ids, start=1):
        element = ir.elements[element_id]
        box = _pixels(element, page_box, image.size)
        if box is not None:
            draw.rectangle(box, outline=(220, 0, 0), width=2)
            label = (box[0], max(0, box[1] - 12))
            draw.rectangle((label[0], label[1], label[0] + 18, label[1] + 12), fill=(220, 0, 0))
            draw.text((label[0] + 3, label[1]), str(position), fill=(255, 255, 255))
        blocks.append(
            {
                "number": position,
                "proposed_role": code_role(container, element),
                "text": " ".join(str(element.content.get("text", "")).split())[:80],
            }
        )
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    title = None
    if container.title_element_id in container.element_ids:
        title = container.element_ids.index(container.title_element_id) + 1
    return LayoutReviewInput(
        element_id=container.id,
        image_png=buffer.getvalue(),
        blocks=blocks,
        order=list(range(1, len(container.element_ids) + 1)),
        title=title,
    )


def _pixels(element: Element, page_box, size) -> tuple[int, int, int, int] | None:
    if element.render.bbox is None:
        return None
    try:
        return pdf_bbox_to_pixels(element.render.bbox, page_box, REVIEW_DPI, 2, size)
    except ValueError:
        # A rule or line has no area to draw a box around
        return None


def code_role(container: Container, element: Element) -> str:
    if element.semantic_type == "heading":
        return "title" if element.id == container.title_element_id else "heading"
    if element.semantic_type == "figure" and element.accessibility.decorative:
        return "decorative"
    return element.semantic_type


def resolve(
    ir: DocumentIR, container: Container, output: LayoutReviewOutput
) -> tuple[list[dict[str, Any]], list[Issue]]:
    # Compare each answer, apply the model's where it decides, and record every decision
    ids = list(container.element_ids)
    by_number = {position: ids[position - 1] for position in range(1, len(ids) + 1)}
    decisions: list[dict[str, Any]] = []
    issues: list[Issue] = []
    page = container.rendered_pages[0]
    model_roles = {block.number: block.role for block in output.blocks}
    for number, element_id in by_number.items():
        element = ir.elements[element_id]
        code = code_role(container, element)
        model = model_roles[number]
        if _same(code, model):
            decisions.append(_decision("role", element_id, code, model, "agreed"))
            continue
        outcome = _apply_role(ir, container, element, code, model)
        decisions.append(_decision("role", element_id, code, model, outcome))
        if outcome == "sent_to_review":
            issues.append(_review_issue(page, element_id, code, model))
    _resolve_title(ir, container, output, by_number, decisions)
    _resolve_order(container, output, by_number, decisions)
    _resolve_joins(ir, container, output, by_number, decisions, issues)
    container.attrs["layout_review"] = {"decisions": decisions}
    return decisions, issues


def _apply_role(
    ir: DocumentIR, container: Container, element: Element, code: str, model: str
) -> Outcome:
    model = SAME_TAGGING.get(model, model)
    if code == "table":
        # A table's rules and columns are drawn in the file, so the rules keep it
        return "code_kept"
    if model == "table":
        if code == "formula":
            # Numbers set in a maths font can be a table; read as plain text until tables are
            # tagged, rather than as an equation
            element.semantic_type = "paragraph"
            element.accessibility.status = "done"
        return "sent_to_review"
    if code in {"figure", "decorative"}:
        if model == "decorative":
            element.accessibility.decorative = True
            element.accessibility.status = "done"
            element.attrs["decorative_by"] = "review"
            return "model_applied"
        if model == "figure":
            element.accessibility.decorative = False
            element.accessibility.status = "needs_description"
            return "model_applied"
        if model == "formula" and not element.attrs.get("contains_picture"):
            # Fraction bars and root signs are drawn as lines, so displayed maths can look like
            # a drawing; whether lines form an equation is a question of meaning
            element.semantic_type = "formula"
            element.subtype = None
            element.accessibility.status = "needs_description"
            return "model_applied"
        # A picture embedded in the page is a fact the rules read from the file
        return "code_kept"
    if model == "decorative":
        words = len(str(element.content.get("text", "")).split())
        if words <= DECORATIVE_TEXT_WORDS:
            element.attrs["artifact"] = True
            return "model_applied"
        return "sent_to_review"
    if model == "figure":
        return "code_kept"
    if code == "formula" and model in TEXT_ROLES and not _scanned(container):
        # A line set mostly in maths fonts is maths, not text or a heading: the fonts are
        # drawn in the file. A label beside an equation can make it look like a heading.
        return "code_kept"
    if {code, model} == {"paragraph", "list_item"} and not _scanned(container):
        # A bullet or number is drawn in the file, so whether a line has one is read there;
        # on a scan it is only part of a picture, so the review decides
        return "code_kept"
    if model == "title":
        _make_heading(element)
        container.title_element_id = element.id
        return "model_applied"
    if model == "heading":
        _make_heading(element)
        if container.title_element_id == element.id:
            container.title_element_id = None
        return "model_applied"
    if model in {"paragraph", "list_item", "formula"}:
        if container.title_element_id == element.id:
            container.title_element_id = None
        element.semantic_type = model  # type: ignore[assignment]
        element.accessibility.role = None
        # A formula is read aloud from its picture; other text is read as it is stored
        element.accessibility.status = "needs_description" if model == "formula" else "done"
        if model == "list_item":
            element.attrs.setdefault("list_id", f"review-{container.id}")
            element.attrs.setdefault("level", 1)
        return "model_applied"
    return "sent_to_review"


def _scanned(container: Container) -> bool:
    return "ocr" in container.attrs.get("review_reasons", [])


def _make_heading(element: Element) -> None:
    element.semantic_type = "heading"
    element.accessibility.status = "done"
    element.attrs.setdefault("level", 1)


def _resolve_title(ir, container, output, by_number, decisions) -> None:
    chosen = [block.number for block in output.blocks if block.role == "title"]
    code = container.title_element_id
    model = by_number[chosen[0]] if chosen else None
    if model == code:
        decisions.append(_decision("title", code, code, model, "agreed"))
    elif model is None:
        # A page keeps a title the rules found: leaving it untitled helps no one navigate
        decisions.append(_decision("title", code, code, None, "code_kept"))
    else:
        decisions.append(_decision("title", model, code, model, "model_applied"))


def _resolve_order(container, output, by_number, decisions) -> None:
    proposed = list(range(1, len(by_number) + 1))
    order = list(output.order)
    if order == proposed:
        decisions.append(_decision("reading_order", None, proposed, order, "agreed"))
        return
    if sorted(order) != proposed:
        decisions.append(_decision("reading_order", None, proposed, order, "code_kept"))
        return
    container.element_ids = [by_number[number] for number in order]
    decisions.append(_decision("reading_order", None, proposed, order, "model_applied"))


def _resolve_joins(ir, container, output, by_number, decisions, issues) -> None:
    figures = {
        number
        for number, element_id in by_number.items()
        if ir.elements[element_id].semantic_type == "figure"
    }
    joined: set[int] = set()
    page = container.rendered_pages[0]
    for group in output.join_figures:
        numbers = sorted(set(group))
        if len(numbers) < 2:
            continue
        if not set(numbers) <= figures:
            issues.append(_review_issue(page, None, "separate", f"join {numbers}"))
            decisions.append(_decision("figure_join", None, "separate", numbers, "sent_to_review"))
            joined.update(number for number in numbers if number in figures)
            continue
        keep = ir.elements[by_number[numbers[0]]]
        for number in numbers[1:]:
            _absorb(ir, container, keep, ir.elements[by_number[number]])
        decisions.append(_decision("figure_join", keep.id, "separate", numbers, "model_applied"))
        joined.update(numbers)
    for number in sorted(figures - joined):
        decisions.append(
            _decision("figure_join", by_number[number], "separate", "separate", "agreed")
        )


def _absorb(ir: DocumentIR, container: Container, keep: Element, other: Element) -> None:
    # One figure takes another's pieces, labels and area
    keep.attrs["pieces"] = sorted({*keep.attrs.get("pieces", []), *other.attrs.get("pieces", [])})
    labels = list(keep.attrs.get("labels", []))
    labels.extend(label for label in other.attrs.get("labels", []) if label not in labels)
    if labels:
        keep.attrs["labels"] = labels
    if keep.render.bbox is not None and other.render.bbox is not None:
        a, b = keep.render.bbox, other.render.bbox
        keep.render.bbox = (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))
    keep.attrs["contains_picture"] = bool(keep.attrs.get("contains_picture")) or bool(
        other.attrs.get("contains_picture")
    )
    keep.attrs.setdefault("joined_ids", []).append(other.id)
    container.element_ids.remove(other.id)
    del ir.elements[other.id]


def _same(code: str, model: str) -> bool:
    return SAME_TAGGING.get(code, code) == SAME_TAGGING.get(model, model)


def _decision(kind: str, element_id, code, model, outcome: Outcome) -> dict[str, Any]:
    return {
        "kind": kind,
        "element_id": element_id,
        "code": code,
        "model": model,
        "agreed": outcome == "agreed",
        "outcome": outcome,
    }


def _review_issue(page: int, element_id: str | None, code: Any, model: Any) -> Issue:
    return Issue(
        element_id=element_id,
        code="layout_review_disagreement",
        severity="warning",
        message=(
            f"On page {page} the layout check and the structure the program read disagree "
            f"({code} or {model}), and it could not be settled automatically. Check this part "
            "of the page."
        ),
        details={"page": page, "code": code, "model": model},
    )


def relevel_headings(ir: DocumentIR) -> None:
    # After the review, larger headings rank higher and no level is skipped
    headings = [
        ir.elements[element_id]
        for container in ir.containers
        for element_id in container.element_ids
        if ir.elements[element_id].semantic_type == "heading"
    ]
    sizes = sorted(
        {round(float(h.attrs.get("font_size", 0)) * 2) / 2 for h in headings}, reverse=True
    )
    ranks = {size: rank + 1 for rank, size in enumerate(sizes)}
    previous = 0
    for heading in headings:
        size = round(float(heading.attrs.get("font_size", 0)) * 2) / 2
        level = min(ranks.get(size, 1), previous + 1, 6)
        heading.attrs["level"] = level
        heading.accessibility.role = f"H{level}"
        previous = level


def agreement_statistics(ir: DocumentIR) -> dict[str, Any]:
    # How often the rules and the model agreed, overall and by kind of decision
    reviewed = [c for c in ir.containers if "layout_review" in c.attrs]
    decisions = [d for c in reviewed for d in c.attrs["layout_review"]["decisions"]]
    if not decisions:
        return {"pages_reviewed": 0, "decisions": 0}
    by_kind: dict[str, Counter[str]] = {}
    for decision in decisions:
        tally = by_kind.setdefault(_category(decision), Counter())
        tally["decisions"] += 1
        tally["agreed"] += decision["agreed"]
    disagreements = Counter(
        container.rendered_pages[0]
        for container in reviewed
        for decision in container.attrs["layout_review"]["decisions"]
        if not decision["agreed"]
    )
    agreed = sum(decision["agreed"] for decision in decisions)
    return {
        "pages_reviewed": len(reviewed),
        "decisions": len(decisions),
        "agreed": agreed,
        "agreement": round(100.0 * agreed / len(decisions), 1),
        "by_kind": {
            kind: {
                "decisions": tally["decisions"],
                "agreed": tally["agreed"],
                "agreement": round(100.0 * tally["agreed"] / tally["decisions"], 1),
            }
            for kind, tally in sorted(by_kind.items())
        },
        "outcomes": dict(Counter(decision["outcome"] for decision in decisions)),
        "most_disagreement_pages": [page for page, _ in disagreements.most_common(5)],
    }


def _category(decision: dict[str, Any]) -> str:
    # Role decisions are grouped by the most specific role either side gave
    if decision["kind"] != "role":
        return decision["kind"]
    roles = {str(decision["code"]), str(decision["model"])}
    for role, category in (
        ("decorative", "decorative"),
        ("figure", "figure"),
        ("table", "table"),
        ("formula", "formula"),
        ("list_item", "list"),
        ("title", "heading"),
        ("heading", "heading"),
    ):
        if role in roles:
            return category
    return "paragraph"
