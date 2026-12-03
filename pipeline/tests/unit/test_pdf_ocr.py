import subprocess
from pathlib import Path

import pikepdf
import pytest
from pdf_pages import make_pdf, text
from PIL import Image

from a11y_pipeline.adapters import get_adapter
from a11y_pipeline.bundle.bundle import Bundle
from a11y_pipeline.render.ocr import find_tesseract
from a11y_pipeline.render.pixeldiff import compare_pdf_pixels

pytestmark = pytest.mark.skipif(find_tesseract() is None, reason="Tesseract is not installed")

SLIDE = (720, 540)
PAGE = (
    text(40, 460, "Search Methods", size=30)
    + "40 386 10 10 re f\n"
    + text(70, 386, "Breadth first explores level by level", size=18)
    + "40 346 10 10 re f\n"
    + text(70, 346, "Depth first follows one branch down", size=18)
)


def _scan(tmp_path: Path, page: str = PAGE) -> Path:
    # The slide as a scanner leaves it: one picture of the page and no text
    drawn = make_pdf(tmp_path / "drawn.pdf", [page], size=SLIDE)
    subprocess.run(["pdftoppm", "-r", "150", "-png", str(drawn), str(tmp_path / "p")], check=True)
    folder = tmp_path / "in"
    folder.mkdir()
    with Image.open(next(tmp_path.glob("p*.png"))) as image:
        image.convert("RGB").save(folder / "scan.pdf", resolution=150)
    return folder / "scan.pdf"


def test_a_scan_is_read_by_ocr_tagged_and_looks_the_same(tmp_path: Path) -> None:
    scan = _scan(tmp_path)
    adapter = get_adapter("pdf")
    bundle = Bundle.from_path(scan.parent)
    result = adapter.preflight(bundle)
    assert result.ok and result.scanned_pages == [1]
    document = adapter.build_ir(bundle, result)
    elements = [document.elements[e] for e in document.containers[0].element_ids]
    roles = [(e.semantic_type, str(e.content.get("text", ""))) for e in elements]
    assert roles[0] == ("heading", "Search Methods")
    # The drawn bullets were found in the picture
    assert [role for role, _ in roles[1:]] == ["list_item", "list_item"]
    assert "Breadth first explores" in roles[1][1]
    assert document.metadata["ocr_pages"] == "1"
    assert "ocr" in document.containers[0].attrs["review_reasons"]
    written = adapter.write_back(
        bundle, document, tmp_path / "out", tmp_path / "changes.txt", tmp_path / "v", scan, 60
    )
    tagged = tmp_path / "out" / "scan.pdf"
    assert compare_pdf_pixels(scan, tagged).identical
    assert not [i for i in written.issues if i.code == "visual_change"]
    words = subprocess.run(["pdftotext", str(tagged), "-"], capture_output=True, text=True)
    assert "Depth first follows" in words.stdout
    with pikepdf.open(tagged) as pdf:
        assert [str(node.S) for node in pdf.Root.StructTreeRoot.K[0].K] == ["/H1", "/L"]


def test_a_drawing_on_a_scan_is_found_and_tagged_as_a_figure(tmp_path: Path) -> None:
    # A diagram of three boxes joined by lines, beside the slide's text
    diagram = "".join(f"2 w {x} 80 60 80 re S\n" for x in (380, 480, 580)) + (
        "2 w 440 120 m 480 120 l S 540 120 m 580 120 l S\n"
    )
    scan = _scan(tmp_path, PAGE + diagram)
    adapter = get_adapter("pdf")
    bundle = Bundle.from_path(scan.parent)
    document = adapter.build_ir(bundle, adapter.preflight(bundle))
    figures = [e for e in document.elements.values() if e.semantic_type == "figure"]
    assert len(figures) == 1
    left, bottom, right, top = figures[0].render.bbox
    assert left < 390 and right > 630 and bottom < 85 and top > 155
    # The slide's text is still read as text
    assert [e.semantic_type for e in document.elements.values()][:3] == [
        "heading",
        "list_item",
        "list_item",
    ]
    figures[0].accessibility.alt_text = "Three boxes in a row joined by lines."
    adapter.write_back(
        bundle, document, tmp_path / "out", tmp_path / "changes.txt", tmp_path / "v", scan, 60
    )
    tagged = tmp_path / "out" / "scan.pdf"
    assert compare_pdf_pixels(scan, tagged).identical
    with pikepdf.open(tagged) as pdf:
        roles = [str(node.S) for node in pdf.Root.StructTreeRoot.K[0].K]
        assert "/Figure" in roles
