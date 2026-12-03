import base64
import binascii
import io
import json
import shutil
from pathlib import Path
from typing import Any
from urllib.parse import unquote_to_bytes

from PIL import Image

from a11y_pipeline.adapters.base import PreparedDocument, WrittenDocument
from a11y_pipeline.adapters.docx import _outline_input
from a11y_pipeline.adapters.html.contrast import plan_contrast
from a11y_pipeline.adapters.html.css import Styles
from a11y_pipeline.adapters.html.parser import parse_html
from a11y_pipeline.adapters.html.source import decode_page, encode_page, read_page
from a11y_pipeline.adapters.html.writer import verify_html, write_html
from a11y_pipeline.adapters.markdown import (
    MAX_SIDE,
    MIN_OCR_WORDS,
    _section_titles,
    outline_issues,
    page_language,
    page_title,
)
from a11y_pipeline.adapters.pptx.preflight import PptxPreflightIssue, PptxPreflightResult
from a11y_pipeline.bundle.bundle import Bundle
from a11y_pipeline.capabilities.base import FigureDescriptionInput
from a11y_pipeline.evaluation.concepts import build_figure_concepts
from a11y_pipeline.evaluation.html_checks import check_html
from a11y_pipeline.ir.models import DocumentIR, Element, Issue
from a11y_pipeline.render.ocr import ocr_words
from a11y_pipeline.render.pages import RenderError, render_pages
from a11y_pipeline.render.pixeldiff import PixelCheck

# A web page is made accessible in its own file: pictures get their descriptions in their alt
# text, headings get the right levels, lines shown as headings are marked as headings, header
# cells say what they head, the page gets its language and title, and faint text is made
# readable where its colour is written. The page looks the same afterwards, apart from those
# colours, and it is read again to prove nothing else changed.

MAX_BYTES = 5_000_000
# A page that runs scripts and shows fewer words than this is built by its scripts
SCRIPT_PAGE_WORDS = 20


class HtmlAdapter:
    def preflight(self, bundle: Bundle) -> Any:
        path = bundle.root / bundle.main_file
        problem = None
        if path.stat().st_size > MAX_BYTES:
            problem = ("file_too_large", "This web page is over 5 MB; split it into parts.")
        else:
            decoded = decode_page(path.read_bytes())
            if decoded is None:
                problem = (
                    "not_text",
                    "This file is not a web page. Save it as HTML text and upload it again.",
                )
            elif _built_by_scripts(decoded.text):
                problem = (
                    "page_built_by_scripts",
                    "This page is put together by scripts when it opens, so the file itself "
                    "holds almost none of what it shows. Save the page as it appears in the "
                    "browser (File > Save Page As, 'Web Page, HTML only') and upload that.",
                )
        if problem is not None:
            issue = PptxPreflightIssue(problem[0], "critical", problem[1], bundle.main_file)
            return PptxPreflightResult(
                ok=False, issues=[issue], missing_critical=[bundle.main_file]
            )
        return PptxPreflightResult(ok=True)

    def build_ir(self, bundle: Bundle, preflight_result: Any) -> DocumentIR:
        decoded = decode_page((bundle.root / bundle.main_file).read_bytes())
        if decoded is None:
            raise ValueError(f"{bundle.main_file} is not a web page")
        ir = parse_html(decoded.text, bundle.main_file, set(bundle.files))
        ir.metadata["encoding"] = decoded.encoding
        return ir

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
        # The outline step's lines, and each picture as the describer sees it with the words
        # around it
        inputs: dict[str, FigureDescriptionInput] = {}
        page = None
        for element in ir.elements.values():
            if element.accessibility.status != "needs_description":
                continue
            if element.subtype == "document_outline":
                inputs[element.id] = _outline_input(ir, element)
            elif element.semantic_type == "figure":
                if page is None:
                    decoded = decode_page((bundle.root / bundle.main_file).read_bytes())
                    page = read_page(decoded.text if decoded is not None else "")
                data = _picture_bytes(bundle, page, element)
                if data is not None and data.lstrip()[:5] == b"%PDF-":
                    data = _first_page(
                        data, run_root / "figure_pdfs" / element.id.replace("/", "-")
                    )
                prepared = _figure_input(bundle, ir, element, data)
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
        # Write the fixes, read the page again to prove only they changed, and check it as a
        # browser and a screen reader would meet it
        source_path = bundle.root / bundle.main_file
        decoded = decode_page(source_path.read_bytes())
        original = decoded.text if decoded is not None else ""
        encoding = decoded.encoding if decoded is not None else "utf-8"
        title = page_title(ir, bundle.main_file) if not ir.metadata.get("title") else ""
        language = "" if ir.metadata.get("language") else page_language(ir)
        written = write_html(original, ir, title, language)
        issues = [*written.issues, *outline_issues(ir)]
        fixes = [
            *json.loads(ir.metadata.get("colour_fixes", "[]")),
            *json.loads(ir.metadata.get("reshaped", "[]")),
        ]
        wrapped = any(o.operation == "wrap_main_content" for o in written.operations)
        found = verify_html(original, written.text, fixes, wrapped)
        text, operations = written.text, written.operations
        if found:
            issues.extend(found)
            text, operations = original, []
        if output_root.exists():
            shutil.rmtree(output_root)
        shutil.copytree(bundle.root, output_root)
        if text != original:
            (output_root / bundle.main_file).write_bytes(encode_page(text, encoding))
        diff_path.parent.mkdir(parents=True, exist_ok=True)
        diff_path.write_text(written.diff if not found else "", encoding="utf-8")
        checks = check_html(text)
        checks.update(_contrast_check(text))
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


def _built_by_scripts(text: str) -> bool:
    page = read_page(text)
    if not any(node.tag == "script" for node in page.nodes):
        return False
    return len(page.body().words().split()) < SCRIPT_PAGE_WORDS and not any(
        node.tag == "img" for node in page.nodes
    )


def _contrast_check(text: str) -> dict[str, bool]:
    # Text whose colours are known, all readable; left out when no text's colours are known
    page = read_page(text)
    plan = plan_contrast(page, Styles(page))
    if not plan.fixes and not plan.unfixed:
        return {}
    return {"contrast": False}


def _picture_bytes(bundle: Bundle, page, element: Element) -> bytes | None:
    if element.attrs.get("embedded"):
        index = element.attrs.get("node")
        if not isinstance(index, int) or index >= len(page.nodes):
            return None
        src = page.nodes[index].attrs.get("src", "")
        head, _, data = src.partition(",")
        try:
            if ";base64" in head.lower():
                return base64.b64decode(data, validate=False)
            return unquote_to_bytes(data)
        except (binascii.Error, ValueError):
            return None
    asset = element.attrs.get("asset")
    if not asset:
        return None
    try:
        return (bundle.root / asset).read_bytes()
    except OSError:
        return None


# A PDF figure, as pandoc embeds one, is shown to the describer as a picture of its first page
PDF_FIGURE_DPI = 150


def _first_page(data: bytes, folder: Path) -> bytes | None:
    folder.mkdir(parents=True, exist_ok=True)
    source = folder / "figure.pdf"
    source.write_bytes(data)
    try:
        pages = render_pages(source, folder, dpi=PDF_FIGURE_DPI)
    except RenderError:
        return None
    return pages[0].read_bytes() if pages else None


def _figure_input(
    bundle: Bundle, ir: DocumentIR, element: Element, data: bytes | None
) -> FigureDescriptionInput | None:
    if not data:
        return None
    try:
        with Image.open(io.BytesIO(data)) as image:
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


def _no_image(element: Element) -> Issue:
    src = element.attrs.get("src") or "embedded in the page"
    return Issue(
        element_id=element.id,
        code="figure_image_unavailable",
        severity="warning",
        message=(
            f"The picture on line {element.attrs.get('line')} ({src}) could not be opened to "
            "describe it. Add a description in its alt text by hand."
        ),
        details={"src": src, "line": element.attrs.get("line")},
    )
