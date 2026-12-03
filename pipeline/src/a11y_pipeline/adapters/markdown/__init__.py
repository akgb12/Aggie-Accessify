import io
import json
import shutil
from pathlib import Path
from typing import Any

from PIL import Image

from a11y_pipeline.adapters.base import PreparedDocument, WrittenDocument
from a11y_pipeline.adapters.docx import _outline_input
from a11y_pipeline.adapters.markdown.html import render_page
from a11y_pipeline.adapters.markdown.parser import parse_markdown
from a11y_pipeline.adapters.markdown.writer import verify_markdown, write_markdown
from a11y_pipeline.adapters.pptx.preflight import PptxPreflightIssue, PptxPreflightResult
from a11y_pipeline.bundle.bundle import Bundle
from a11y_pipeline.capabilities.base import FigureDescriptionInput
from a11y_pipeline.evaluation.concepts import build_figure_concepts
from a11y_pipeline.evaluation.html_checks import check_html
from a11y_pipeline.ir.models import DocumentIR, Element, Issue
from a11y_pipeline.render.ocr import ocr_words
from a11y_pipeline.render.pixeldiff import PixelCheck

# A Markdown file is made accessible in its own text, as LaTeX is: pictures get their
# descriptions in their alt text, lines used as headings become headings, and headings stop
# skipping levels. Alongside it comes a web page made from it that a screen reader can use.

MAX_BYTES = 5_000_000
MIN_OCR_WORDS = 5
# A picture is shown to the describer at most this large
MAX_SIDE = 1600


class MarkdownAdapter:
    def preflight(self, bundle: Bundle) -> Any:
        # A Markdown file opens as UTF-8 text of a sensible size
        path = bundle.root / bundle.main_file
        problem = None
        if path.stat().st_size > MAX_BYTES:
            problem = ("file_too_large", "This Markdown file is over 5 MB; split it into parts.")
        else:
            try:
                path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                problem = (
                    "not_utf8",
                    "This file is not UTF-8 text. Save it as UTF-8 in your editor and upload it "
                    "again.",
                )
        if problem is not None:
            issue = PptxPreflightIssue(problem[0], "critical", problem[1], bundle.main_file)
            return PptxPreflightResult(
                ok=False, issues=[issue], missing_critical=[bundle.main_file]
            )
        return PptxPreflightResult(ok=True)

    def build_ir(self, bundle: Bundle, preflight_result: Any) -> DocumentIR:
        source = (bundle.root / bundle.main_file).read_text(encoding="utf-8")
        return parse_markdown(source, bundle.main_file, set(bundle.files))

    def summarize(self, ir: DocumentIR) -> str:
        lines = [f"{len(ir.containers)} sections"]
        for element in ir.elements.values():
            text = str(element.content.get("text", ""))[:60]
            lines.append(
                f"{element.id} {element.semantic_type} {element.accessibility.status} {text}"
            )
        return "\n".join(lines) + "\n"

    def prepare(
        self,
        bundle: Bundle,
        ir: DocumentIR,
        run_root: Path,
        timeout_seconds: int,
    ) -> PreparedDocument:
        # Each picture as the describer sees it, with the words around it; each equation that
        # cannot be shown as MathML with its LaTeX; the outline step's lines
        inputs: dict[str, FigureDescriptionInput] = {}
        for element in ir.elements.values():
            if element.subtype == "document_outline":
                if element.accessibility.status == "needs_description":
                    inputs[element.id] = _outline_input(ir, element)
            elif element.semantic_type == "formula":
                if element.accessibility.status == "needs_description":
                    inputs[element.id] = _formula_input(ir, element)
            elif element.semantic_type == "figure":
                if element.accessibility.status != "needs_description":
                    continue
                prepared = _figure_input(bundle, ir, element)
                if prepared is None:
                    element.accessibility.status = "needs_review"
                    ir.issues.append(_no_image(element))
                else:
                    inputs[element.id] = prepared
        return PreparedDocument(ir=ir, figure_inputs=inputs, original_pdf=None, marked_pdf=None)

    def write_back(
        self,
        bundle: Bundle,
        ir: DocumentIR,
        output_root: Path,
        diff_path: Path,
        verification_root: Path,
        original_pdf: Path | None,
        timeout_seconds: int,
    ) -> WrittenDocument:
        # Write the fixes, read the file again to prove only they changed, and make the web
        # page from the result
        source_path = bundle.root / bundle.main_file
        original = source_path.read_text(encoding="utf-8")
        written = write_markdown(original, ir)
        issues = [*written.issues, *outline_issues(ir)]
        found = verify_markdown(original, written.text, ir, bundle.main_file)
        text, operations = written.text, written.operations
        if found:
            issues.extend(found)
            text, operations = original, []
        if output_root.exists():
            shutil.rmtree(output_root)
        shutil.copytree(bundle.root, output_root)
        (output_root / bundle.main_file).write_text(text, encoding="utf-8")
        diff_path.parent.mkdir(parents=True, exist_ok=True)
        diff_path.write_text(written.diff if not found else "", encoding="utf-8")
        page = render_page(
            text,
            (output_root / bundle.main_file).parent,
            page_title(ir, bundle.main_file),
            page_language(ir),
            _spoken(ir),
            output_root,
        )
        (output_root.parent / "updated.html").write_text(page, encoding="utf-8")
        checks = check_html(page)
        ir.metadata["html_checks"] = json.dumps(checks, sort_keys=True)
        return WrittenDocument(
            project_root=output_root,
            diff_path=diff_path,
            issues=issues,
            operations=operations,
            pixel_check=PixelCheck(
                identical=not found, original_pages=0, candidate_pages=0, different_pages=[]
            ),
        )


def outline_issues(ir: DocumentIR) -> list[Issue]:
    # The outline step could not decide which lines are headings, so none was made one
    outline = next((e for e in ir.elements.values() if e.subtype == "document_outline"), None)
    if outline is None or outline.accessibility.status != "failed":
        return []
    return [
        Issue(
            element_id=outline.id,
            code="outline_failed",
            severity="warning",
            message=(
                "Which lines are headings could not be decided this time, so lines that look like "
                "headings were left as text. Run it again, or mark headings yourself."
            ),
            details={},
        )
    ]


def page_title(ir: DocumentIR, main_file: str) -> str:
    # The title the author gave, the first top-level heading, or the one the outline step
    # proposed, then the file's name
    outline = next((e for e in ir.elements.values() if e.subtype == "document_outline"), None)
    proposed = str(outline.content.get("text", "")) if outline is not None else ""
    for title in (ir.metadata.get("title"), ir.metadata.get("title_proposed"), proposed):
        if title and title.strip():
            return " ".join(title.split())
    return Path(main_file).stem.replace("_", " ").replace("-", " ")


def page_language(ir: DocumentIR) -> str:
    return ir.metadata.get("language") or ir.metadata.get("language_proposed") or "en"


def _spoken(ir: DocumentIR) -> dict[str, str]:
    return {
        str(element.content.get("tex", "")).strip(): str(element.accessibility.alt_text)
        for element in ir.elements.values()
        if element.semantic_type == "formula" and element.accessibility.alt_text
    }


def _figure_input(
    bundle: Bundle, ir: DocumentIR, element: Element
) -> FigureDescriptionInput | None:
    asset = element.attrs.get("asset")
    if not asset:
        return None
    try:
        with Image.open(bundle.root / asset) as image:
            picture = image.convert("RGBA")
            background = Image.new("RGBA", picture.size, (255, 255, 255, 255))
            picture = Image.alpha_composite(background, picture).convert("RGB")
            picture.thumbnail((MAX_SIDE, MAX_SIDE))
            buffer = io.BytesIO()
            picture.save(buffer, format="PNG")
    except (OSError, ValueError, Image.DecompressionBombError):
        return None
    png = buffer.getvalue()
    nearby = [str(text) for text in element.attrs.get("nearby", [])]
    ir.issues.extend(build_figure_concepts(element, nearby).issues)
    drawn: list[str] = []
    read = ocr_words(png)
    if read is not None and len(read) >= MIN_OCR_WORDS:
        drawn.extend(read)
    else:
        element.attrs["text_unverifiable"] = True
    title, others = _section_titles(ir, element)
    return FigureDescriptionInput(
        element_id=element.id,
        subtype=element.subtype or "image",
        image_png=png,
        source_code=None,
        visible_labels=[],
        slide_title=title,
        nearby_text=nearby,
        rendered_text=drawn,
        other_titles=others,
    )


def _formula_input(ir: DocumentIR, element: Element) -> FigureDescriptionInput:
    title, _ = _section_titles(ir, element)
    tex = str(element.content.get("tex", ""))
    return FigureDescriptionInput(
        element_id=element.id,
        subtype="formula",
        image_png=b"",
        source_code=tex,
        visible_labels=[],
        slide_title=title,
        nearby_text=[],
        rendered_text=[],
    )


def _section_titles(ir: DocumentIR, element: Element) -> tuple[str | None, list[str]]:
    titles: list[str | None] = []
    at = 0
    for index, container in enumerate(ir.containers):
        heading = ir.elements.get(container.title_element_id or "")
        titles.append(str(heading.content.get("text", "")) if heading is not None else None)
        if element.id in container.element_ids:
            at = index
    others = [t for i, t in enumerate(titles) if t and abs(i - at) == 1]
    return titles[at] if titles else None, others


def _no_image(element: Element) -> Issue:
    src = element.attrs.get("src", "")
    return Issue(
        element_id=element.id,
        code="figure_image_unavailable",
        severity="warning",
        message=(
            f"The picture {src} could not be opened to describe it. Add a description in its "
            "alt text by hand."
        ),
        details={"src": src},
    )
