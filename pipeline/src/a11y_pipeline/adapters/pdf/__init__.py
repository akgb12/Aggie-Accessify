import hashlib
import shutil
from pathlib import Path
from typing import Any

import pikepdf

from a11y_pipeline.adapters.base import PreparedDocument, WrittenDocument
from a11y_pipeline.adapters.context import element_text, figure_context
from a11y_pipeline.adapters.pdf.content import read_page
from a11y_pipeline.adapters.pdf.document import build_document
from a11y_pipeline.adapters.pdf.existing import existing_descriptions, keep_existing
from a11y_pipeline.adapters.pdf.findings import duplicate_titles, vague_links
from a11y_pipeline.adapters.pdf.layout import analyze_document
from a11y_pipeline.adapters.pdf.ocr import ocr_copy
from a11y_pipeline.adapters.pdf.preflight import PdfPreflightResult, preflight
from a11y_pipeline.adapters.pdf.steps import drop_step_repeats
from a11y_pipeline.adapters.pdf.tagging import tag_document
from a11y_pipeline.adapters.pdf.words import read_words
from a11y_pipeline.adapters.pptx.writer import decorative_now
from a11y_pipeline.adapters.rendered_words import DrawnWords
from a11y_pipeline.bundle.bundle import Bundle
from a11y_pipeline.capabilities.base import FigureDescriptionInput
from a11y_pipeline.evaluation.concepts import build_figure_concepts
from a11y_pipeline.evaluation.page_contrast import faint_text_issues
from a11y_pipeline.evaluation.verapdf import run_verapdf
from a11y_pipeline.ir.models import DocumentIR, Element, Issue
from a11y_pipeline.render.crop import crop_pdf_bbox, crop_pdf_boxes
from a11y_pipeline.render.ocr import ocr_words
from a11y_pipeline.render.pixeldiff import compare_pdf_pixels

__all__ = ["PdfAdapter"]

# OCR that finds fewer words than this has probably missed the picture's text
MIN_OCR_WORDS = 5
# On a page of a document, the text this many blocks before and after a figure is its context
NEARBY_BLOCKS = 2
# Formulas are small and dense, so they are shown sharper than figures
FORMULA_DPI = 300


class PdfAdapter:
    def preflight(self, bundle: Bundle) -> Any:
        # Open the PDF and decide how it is handled: tagged, untagged, scanned or unreadable
        return preflight(bundle)

    def build_ir(self, bundle: Bundle, preflight_result: Any) -> DocumentIR:
        # Read every page's pieces and words, and read the layout from them
        given = bundle.root / bundle.main_file
        scanned = []
        if isinstance(preflight_result, PdfPreflightResult):
            scanned = preflight_result.scanned_pages
        path = ocr_copy(given, scanned) or given
        with pikepdf.open(path) as pdf:
            pages = [read_page(page) for page in pdf.pages]
            metadata = _metadata(pdf)
            described = existing_descriptions(pdf, pages)
            labels = [str(page.label or "") for page in pdf.pages]
            words = read_words(path, [page.page_box for page in pages])
            links = vague_links(pdf, words)
        layout = analyze_document(pages, words)
        document_id = hashlib.sha256(given.read_bytes()).hexdigest()[:16]
        if isinstance(preflight_result, PdfPreflightResult):
            metadata["route"] = preflight_result.route
        if path != given:
            metadata["ocr_pages"] = ",".join(str(page) for page in scanned)
        document = build_document(layout, pages, bundle.main_file, document_id, metadata)
        keep_existing(document, pages, described)
        drop_step_repeats(document, labels)
        document.issues.extend([*duplicate_titles(document, labels), *links])
        return document

    def summarize(self, ir: DocumentIR) -> str:
        lines = [f"{len(ir.containers)} pages"]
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
        # What the model sees for each figure: its crop, the words drawn on it and the text
        # around it. The PDF itself is the rendering every check compares against.
        source = _source(bundle, ir)
        original = run_root / "work" / "render" / "original.pdf"
        original.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, original)
        drawn_words = DrawnWords(original)
        figure_inputs: dict[str, FigureDescriptionInput] = {}
        for element in ir.elements.values():
            if (
                element.semantic_type != "figure"
                or element.accessibility.status != "needs_description"
            ):
                continue
            if not element.render.pages or element.render.bbox is None:
                continue
            crop = run_root / "crops" / f"{element.id.replace('/', '_')}.png"
            crop_pdf_bbox(original, element.render.pages[0], element.render.bbox, crop)
            image = crop.read_bytes()
            title, nearby = _context(ir, element)
            labels = [str(label) for label in element.attrs.get("labels", [])]
            if element.subtype == "diagram":
                concepts = build_figure_concepts(element, nearby, labels, [])
                element.fidelity.required_concepts = list(concepts.required)
                element.fidelity.excluded_concepts = list(concepts.excluded)
                ir.issues.extend(concepts.issues)
            else:
                ir.issues.extend(build_figure_concepts(element, nearby).issues)
            drawn = list(labels) + drawn_words.inside(element)
            if element.attrs.get("contains_picture"):
                read = ocr_words(image)
                if read is not None and len(read) >= MIN_OCR_WORDS:
                    drawn.extend(read)
                else:
                    element.attrs["text_unverifiable"] = True
            figure_inputs[element.id] = FigureDescriptionInput(
                element_id=element.id,
                subtype=element.subtype or "other",
                image_png=image,
                source_code=None,
                visible_labels=labels if element.subtype == "diagram" else [],
                slide_title=title,
                nearby_text=nearby,
                rendered_text=drawn,
                other_titles=_neighbour_titles(ir, element.render.pages[0]),
            )
        figure_inputs.update(formula_inputs(ir, original, run_root / "crops"))
        return PreparedDocument(
            ir=ir, figure_inputs=figure_inputs, original_pdf=original, marked_pdf=None
        )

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
        # Tag the PDF, then prove every page looks the same and check it against PDF/UA
        source = _source(bundle, ir)
        if output_root.exists():
            shutil.rmtree(output_root)
        destination = output_root / bundle.main_file
        result = tag_document(source, ir, destination)
        pixels = compare_pdf_pixels(original_pdf or source, destination)
        issues = list(result.issues)
        for page in pixels.different_pages:
            issues.append(
                Issue(
                    element_id=None,
                    code="visual_change",
                    severity="veto",
                    message=f"The update changed page {page}",
                    details={"page": page, "element_ids": []},
                )
            )
        check = run_verapdf(destination)
        if check.ran and not check.passed:
            issues.append(
                Issue(
                    element_id=None,
                    code="tagged_pdf_not_compliant",
                    severity="warning",
                    message="veraPDF found parts of the tagged PDF that do not meet PDF/UA",
                    details={"pass_rate": check.pass_rate},
                )
            )
        # Colours cannot change without changing how the PDF looks, so faint text is reported
        issues.extend(
            faint_text_issues(
                original_pdf or source, verification_root / "contrast", "in the original file"
            )
        )
        _write_changes(ir, diff_path)
        return WrittenDocument(
            project_root=output_root,
            diff_path=diff_path,
            issues=issues,
            operations=result.operations,
            pixel_check=pixels,
        )


def _source(bundle: Bundle, ir: DocumentIR) -> Path:
    # The PDF the run works on: the one given, or its copy with a text layer on scanned pages
    given = bundle.root / bundle.main_file
    pages = [int(page) for page in ir.metadata.get("ocr_pages", "").split(",") if page]
    return ocr_copy(given, pages) or given


def _metadata(pdf: pikepdf.Pdf) -> dict[str, str]:
    title = str(pdf.docinfo.get("/Title", "")).strip()
    language = str(pdf.Root.get("/Lang", "")).strip()
    metadata = {"title": title, "language": language}
    producer = str(pdf.docinfo.get("/Producer", "")).strip()
    if producer:
        metadata["producer"] = producer
    return metadata


def formula_inputs(
    ir: DocumentIR, original: Path, crops: Path, skip: set[str] | None = None
) -> dict[str, FigureDescriptionInput]:
    # What the model sees for each formula to read aloud: a sharp crop of it, the text the PDF
    # stores for it, and the blocks around it
    wanted: dict[int, list[Element]] = {}
    for element in ir.elements.values():
        if (
            element.semantic_type != "formula"
            or element.accessibility.status != "needs_description"
            or element.accessibility.locked
            or element.id in (skip or set())
            or not element.render.pages
            or element.render.bbox is None
        ):
            continue
        wanted.setdefault(element.render.pages[0], []).append(element)
    inputs: dict[str, FigureDescriptionInput] = {}
    for page, elements in sorted(wanted.items()):
        paths = {e.id: crops / f"{e.id.replace('/', '_')}.png" for e in elements}
        crop_pdf_boxes(
            original,
            page,
            [(e.render.bbox, paths[e.id]) for e in elements if e.render.bbox is not None],
            dpi=FORMULA_DPI,
        )
        for element in elements:
            title, _ = figure_context(ir, element)
            stored = [element_text(element) or ""]
            # Text OCR read from a scan's maths is too rough to check a reading against
            scanned = "ocr" in _container(ir, element).attrs.get("review_reasons", [])
            inputs[element.id] = FigureDescriptionInput(
                element_id=element.id,
                subtype="formula",
                image_png=paths[element.id].read_bytes(),
                source_code=None,
                visible_labels=[],
                slide_title=title,
                nearby_text=_around(ir, element),
                rendered_text=[] if scanned else stored,
                image_text=stored if scanned else [],
            )
    return inputs


def _container(ir: DocumentIR, element: Element):
    return next(c for c in ir.containers if element.id in c.element_ids)


def _around(ir: DocumentIR, element: Element) -> list[str]:
    container = _container(ir, element)
    order = container.element_ids
    at = order.index(element.id)
    around = order[max(0, at - NEARBY_BLOCKS) : at] + order[at + 1 : at + 1 + NEARBY_BLOCKS]
    texts = [element_text(ir.elements[element_id]) for element_id in around]
    return [text for text in texts if text]


def _context(ir: DocumentIR, figure: Element) -> tuple[str | None, list[str]]:
    # On a slide, everything else on it; on a page of a document, the text just around it
    title, nearby = figure_context(ir, figure)
    container = next(c for c in ir.containers if figure.id in c.element_ids)
    if container.kind == "slide":
        return title, nearby
    return title, _around(ir, figure)


def _neighbour_titles(ir: DocumentIR, number: int) -> list[str]:
    titles: list[str] = []
    for container in ir.containers:
        page = container.rendered_pages[0] if container.rendered_pages else 0
        if abs(page - number) == 1 and container.title_element_id is not None:
            text = element_text(ir.elements[container.title_element_id])
            if text:
                titles.append(text)
    return titles


def _write_changes(ir: DocumentIR, diff_path: Path) -> None:
    # A readable list of what the tagged PDF now says about each page
    lines: list[str] = []
    for container in ir.containers:
        page = container.rendered_pages[0] if container.rendered_pages else 0
        for element_id in container.element_ids:
            element = ir.elements[element_id]
            if element.semantic_type == "heading":
                level = element.attrs.get("level", 1)
                lines.append(f"+ page {page}: heading level {level}: {element_text(element)}")
            elif element.semantic_type == "figure":
                if element.accessibility.decorative or decorative_now(element):
                    lines.append(f"~ page {page}: picture marked decorative")
                elif element.accessibility.alt_text:
                    lines.append(
                        f"+ page {page}: figure described: {element.accessibility.alt_text}"
                    )
            elif element.semantic_type == "formula" and element.accessibility.alt_text:
                lines.append(f"+ page {page}: formula read as: {element.accessibility.alt_text}")
            elif element.semantic_type == "table" and element.attrs.get("cells"):
                cells = element.attrs["cells"]
                headed = " with a header row" if element.attrs.get("header_rows") else ""
                lines.append(
                    f"+ page {page}: table of {len(cells)} rows and {len(cells[0])} columns{headed}"
                )
        lists = {
            element.attrs.get("list_id")
            for element_id in container.element_ids
            if (element := ir.elements[element_id]).semantic_type == "list_item"
        }
        if lists:
            lines.append(f"+ page {page}: {len(lists)} list(s) marked as lists")
    lines.append("+ document: tagged for screen readers, with title and language set")
    diff_path.parent.mkdir(parents=True, exist_ok=True)
    diff_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
