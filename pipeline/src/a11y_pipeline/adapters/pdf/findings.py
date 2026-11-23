import pikepdf

from a11y_pipeline.adapters.docx.parser import VAGUE_LINK_TEXT
from a11y_pipeline.adapters.pdf.layout import Word
from a11y_pipeline.ir.models import DocumentIR, Issue

# What a PDF's author should change, reported rather than fixed, because the fix is a change
# to what the page says: slides that share a title, and links whose words say nothing alone.


def duplicate_titles(ir: DocumentIR, labels: list[str]) -> list[Issue]:
    # Screen-reader users jump between slides by title, so repeated titles look like one
    # slide. The steps of one Beamer slide share its page label and count as one slide.
    slides: dict[str, list[tuple[int, str]]] = {}
    seen: set[str] = set()
    for container in ir.containers:
        if container.kind != "slide" or container.title_element_id is None:
            continue
        number = container.rendered_pages[0]
        label = labels[number - 1] if 0 < number <= len(labels) else ""
        slide = label or str(number)
        if slide in seen:
            continue
        seen.add(slide)
        title = ir.elements[container.title_element_id]
        text = " ".join(str(title.content.get("text", "")).split())
        if text:
            slides.setdefault(text.casefold(), []).append((number, title.id))
    issues: list[Issue] = []
    for shared in slides.values():
        if len(shared) < 2:
            continue
        pages = [number for number, _ in shared]
        listed = ", ".join(str(number) for number in pages)
        for number, element_id in shared:
            issues.append(
                Issue(
                    element_id=element_id,
                    code="duplicate_title",
                    severity="warning",
                    message=(
                        f"The slides on pages {listed} share this title, so in a list of "
                        "slides they look the same. Add a word that tells them apart, such as "
                        '"(continued)" or the example shown.'
                    ),
                    details={"page": number, "pages": pages},
                )
            )
    return issues


def vague_links(pdf: pikepdf.Pdf, words: list[list[Word]]) -> list[Issue]:
    # A link whose words are only "here" or "click here" says nothing read out of context
    issues: list[Issue] = []
    for number, page in enumerate(pdf.pages, start=1):
        for annotation in page.obj.get("/Annots", []):
            if not isinstance(annotation, pikepdf.Dictionary):
                continue
            if str(annotation.get("/Subtype", "")) != "/Link" or "/Rect" not in annotation:
                continue
            left, bottom, right, top = sorted_rect([float(v) for v in annotation.Rect])
            inside = [
                word.text
                for word in (words[number - 1] if number <= len(words) else [])
                if left - 1 <= (word.bbox[0] + word.bbox[2]) / 2 <= right + 1
                and bottom - 1 <= (word.bbox[1] + word.bbox[3]) / 2 <= top + 1
            ]
            text = " ".join(inside)
            if text.lower().strip(" .") in VAGUE_LINK_TEXT:
                issues.append(
                    Issue(
                        element_id=None,
                        code="vague_link_text",
                        severity="warning",
                        message=(
                            f'A link on page {number} reads only "{text}", which says nothing '
                            "out of context. Use words that say where it goes, such as the "
                            "page's name."
                        ),
                        details={"page": number, "text": text},
                    )
                )
    return issues


def sorted_rect(values: list[float]) -> tuple[float, float, float, float]:
    return (
        min(values[0], values[2]),
        min(values[1], values[3]),
        max(values[0], values[2]),
        max(values[1], values[3]),
    )
