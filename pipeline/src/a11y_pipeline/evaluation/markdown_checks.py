import json

from a11y_pipeline.ir.models import DocumentIR

# The A components for a Markdown file, measured on its document model and on the web page the
# run made from it. Names follow the other formats' metrics they stand in for.


def markdown_accessibility_metrics(
    ir: DocumentIR, figure_score: float | None
) -> dict[str, float | None]:
    checks: dict[str, bool] = json.loads(ir.metadata.get("html_checks", "{}"))
    return {
        "I": figure_score,
        "H": _share(checks, ("one_top_heading", "heading_order")),
        "M": _formula_share(ir),
        "T": _table_share(ir),
        "D": _share(checks, ("language", "title")),
        "C": 100.0 * sum(checks.values()) / len(checks) if checks else None,
    }


def _share(checks: dict[str, bool], names: tuple[str, ...]) -> float | None:
    present = [checks[name] for name in names if name in checks]
    return 100.0 * sum(present) / len(present) if present else None


def _formula_share(ir: DocumentIR) -> float | None:
    # Maths shown as MathML, or read aloud by a reading the run wrote
    formulas = [e for e in ir.elements.values() if e.semantic_type == "formula"]
    if not formulas:
        return None
    readable = [
        e
        for e in formulas
        if e.accessibility.role == "MathML"
        or (e.accessibility.status == "model_generated" and e.accessibility.alt_text)
    ]
    return 100.0 * len(readable) / len(formulas)


def _table_share(ir: DocumentIR) -> float | None:
    tables = [e for e in ir.elements.values() if e.semantic_type == "table"]
    if not tables:
        return None
    if ir.source_format == "html":
        # A table used for layout is said to be one; a table of data needs header cells
        named = [t for t in tables if t.attrs.get("mark_layout") or t.attrs.get("header_cells")]
        return 100.0 * len(named) / len(tables)
    named = [t for t in tables if any(str(c).strip() for c in (t.attrs.get("rows") or [[]])[0])]
    return 100.0 * len(named) / len(tables)
