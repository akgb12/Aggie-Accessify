from a11y_pipeline.evaluation.pdf_checks import PdfCheckResult
from a11y_pipeline.ir.models import DocumentIR

# The A components for a PDF that came in as a PDF, measured on the tagged copy the run made
# and on the structure it was given. Names follow the Beamer metrics they stand in for.

METADATA_CHECKS = ("language", "info_title", "xmp_title", "display_document_title")


def pdf_source_accessibility_metrics(
    ir: DocumentIR, figure_score: float | None, checks: PdfCheckResult | None
) -> dict[str, float | None]:
    return {
        "T": _tagged_share(checks),
        "R": _clear_order_share(ir),
        "H": _heading_structure(ir),
        "I": figure_score,
        "B": None,
        "M": _formula_share(ir),
        "D": _metadata_share(checks),
        "C": _checks_share(checks),
    }


def _tagged_share(checks: PdfCheckResult | None) -> float | None:
    # How much of the drawn text a screen reader reaches as tagged content or skips as an
    # artifact, rather than meeting unmarked
    if checks is None or not checks.pages:
        return None
    total = sum(page.total_text_operators for page in checks.pages)
    unmarked = sum(page.unmarked_text_operators for page in checks.pages)
    if total == 0:
        return 100.0
    return 100.0 * (total - unmarked) / total


def _clear_order_share(ir: DocumentIR) -> float | None:
    # Pages whose reading order follows their layout, as against those left for a check
    pages = [container for container in ir.containers if container.element_ids]
    if not pages:
        return None
    clear = [page for page in pages if page.attrs.get("order_decision") != "unclear"]
    return 100.0 * len(clear) / len(pages)


def _heading_structure(ir: DocumentIR) -> float | None:
    # Every slide titled, and no heading more than one level below the one before it
    slides = [container for container in ir.containers if container.kind == "slide"]
    headings = [
        int(element.attrs.get("level", 1))
        for container in ir.containers
        for element_id in container.element_ids
        if (element := ir.elements[element_id]).semantic_type == "heading"
    ]
    if not slides and not headings:
        return None
    parts: list[float] = []
    if slides:
        parts.append(sum(slide.title_element_id is not None for slide in slides) / len(slides))
    if headings:
        steps = [1] + [
            1 if current <= previous + 1 else 0
            for previous, current in zip(headings, headings[1:], strict=False)
        ]
        parts.append(sum(steps) / len(steps) * (1.0 if headings[0] == 1 else 0.5))
    return 100.0 * sum(parts) / len(parts)


def _formula_share(ir: DocumentIR) -> float | None:
    # Formulas a screen reader can speak, from a description the run wrote or checked
    formulas = [element for element in ir.elements.values() if element.semantic_type == "formula"]
    described = [
        formula
        for formula in formulas
        if formula.accessibility.status in {"model_generated", "done"}
        and (formula.accessibility.alt_text or "").strip()
    ]
    if not described:
        return None
    return 100.0 * len(described) / len(formulas)


def _metadata_share(checks: PdfCheckResult | None) -> float | None:
    if checks is None:
        return None
    return (
        100.0
        * sum(bool(checks.checks.get(name)) for name in METADATA_CHECKS)
        / len(METADATA_CHECKS)
    )


def _checks_share(checks: PdfCheckResult | None) -> float | None:
    if checks is None or not checks.checks:
        return None
    return 100.0 * sum(checks.checks.values()) / len(checks.checks)
