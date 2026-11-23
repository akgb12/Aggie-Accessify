import io
import json
import re
import shutil
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from a11y_pipeline.adapters.base import PreparedDocument, WrittenDocument
from a11y_pipeline.adapters.docx import _outline_input
from a11y_pipeline.adapters.markdown import (
    _section_titles,
    outline_issues,
    page_language,
    page_title,
)
from a11y_pipeline.adapters.markdown.html import render_page
from a11y_pipeline.adapters.pptx.preflight import PptxPreflightIssue, PptxPreflightResult
from a11y_pipeline.adapters.text.parser import parse_text
from a11y_pipeline.adapters.text.writer import write_text_markdown
from a11y_pipeline.bundle.bundle import Bundle
from a11y_pipeline.bundle.text_decode import decode_text
from a11y_pipeline.capabilities.base import FigureDescriptionInput
from a11y_pipeline.evaluation.html_checks import check_html
from a11y_pipeline.ir.models import DocumentIR, Element, Issue
from a11y_pipeline.render.pixeldiff import PixelCheck

# A plain text file is made accessible as Markdown, which marks the structure plain text cannot:
# headings, lists, tables, code and drawings, each drawing with a description. Alongside it
# comes the same web page a Markdown file gets. The text itself is never changed.

MAX_BYTES = 5_000_000
# How a drawing is shown to the describer: each character in a cell of this size
CELL = (11, 22)
FONT_SIZE = 18
MARGIN = 16


class TextAdapter:
    def preflight(self, bundle: Bundle) -> Any:
        path = bundle.root / bundle.main_file
        problem = None
        if path.stat().st_size > MAX_BYTES:
            problem = ("file_too_large", "This text file is over 5 MB; split it into parts.")
        elif decode_text(path.read_bytes()) is None:
            problem = (
                "not_text",
                "This file is not plain text. Save it as plain text (UTF-8) in your editor and "
                "upload it again.",
            )
        if problem is not None:
            issue = PptxPreflightIssue(problem[0], "critical", problem[1], bundle.main_file)
            return PptxPreflightResult(
                ok=False, issues=[issue], missing_critical=[bundle.main_file]
            )
        return PptxPreflightResult(ok=True)

    def build_ir(self, bundle: Bundle, preflight_result: Any) -> DocumentIR:
        decoded = decode_text((bundle.root / bundle.main_file).read_bytes())
        if decoded is None:
            raise ValueError(f"{bundle.main_file} is not plain text")
        ir = parse_text(decoded.text, bundle.main_file)
        ir.metadata["encoding"] = decoded.encoding
        if decoded.repaired:
            ir.issues.append(
                Issue(
                    element_id=None,
                    code="encoding_repaired",
                    severity="info",
                    message=(
                        "Some characters had been saved in two encodings at once (such as â€™ "
                        "for ’). They were put back in the Markdown and the web page."
                    ),
                    details={},
                )
            )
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
        # The outline step's lines, and each drawing as the describer sees it with its text
        inputs: dict[str, FigureDescriptionInput] = {}
        for element in ir.elements.values():
            if element.accessibility.status != "needs_description":
                continue
            if element.subtype == "document_outline":
                inputs[element.id] = _outline_input(ir, element)
            elif element.semantic_type == "figure":
                inputs[element.id] = _drawing_input(ir, element)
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
        # The Markdown and the web page sit beside the unchanged project
        decoded = decode_text((bundle.root / bundle.main_file).read_bytes())
        source = decoded.text if decoded is not None else ""
        written = write_text_markdown(source, ir)
        if output_root.exists():
            shutil.rmtree(output_root)
        shutil.copytree(bundle.root, output_root)
        (output_root.parent / "updated.md").write_text(written.text, encoding="utf-8")
        diff_path.parent.mkdir(parents=True, exist_ok=True)
        diff_path.write_text(written.diff, encoding="utf-8")
        page = render_page(
            written.text,
            (output_root / bundle.main_file).parent,
            page_title(ir, bundle.main_file),
            page_language(ir),
            {},
            output_root,
        )
        (output_root.parent / "updated.html").write_text(page, encoding="utf-8")
        ir.metadata["html_checks"] = json.dumps(check_html(page), sort_keys=True)
        return WrittenDocument(
            project_root=output_root,
            diff_path=diff_path,
            issues=[*written.issues, *outline_issues(ir)],
            operations=written.operations,
            pixel_check=PixelCheck(
                identical=True, original_pages=0, candidate_pages=0, different_pages=[]
            ),
        )


def _drawing_input(ir: DocumentIR, element: Element) -> FigureDescriptionInput:
    art = str(element.attrs.get("art", ""))
    title, others = _section_titles(ir, element)
    return FigureDescriptionInput(
        element_id=element.id,
        subtype="diagram",
        image_png=draw_text(art),
        source_code=art,
        visible_labels=[],
        slide_title=title,
        nearby_text=[str(text) for text in element.attrs.get("nearby", [])],
        rendered_text=re.findall(r"[^\W_]{2,}", art),
        other_titles=others,
    )


def draw_text(art: str) -> bytes:
    # The drawing as a picture: every character in its own cell, so columns line up as they do
    # in a monospaced editor whatever the font
    rows = art.split("\n")
    columns = max((len(row) for row in rows), default=1)
    size = (columns * CELL[0] + 2 * MARGIN, len(rows) * CELL[1] + 2 * MARGIN)
    image = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=FONT_SIZE)
    for row, line in enumerate(rows):
        for column, character in enumerate(line):
            if not character.isspace():
                x = MARGIN + column * CELL[0] + CELL[0] / 2
                y = MARGIN + row * CELL[1] + CELL[1] / 2
                draw.text((x, y), character, fill="black", font=font, anchor="mm")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()
