import json
import sys
from pathlib import Path

import pikepdf
import pytest
from pdf_pages import make_pdf, picture, text

from a11y_pipeline.adapters import adapter_name_for, get_adapter
from a11y_pipeline.bundle.bundle import Bundle
from a11y_pipeline.bundle.mainfile import list_main_files
from a11y_pipeline.cli import _good_fake_response
from a11y_pipeline.config import Settings
from a11y_pipeline.models.fake import FakeModelClient
from a11y_pipeline.render.pixeldiff import compare_pdf_pixels
from a11y_pipeline.runs.folder import run_to_folder

SLIDE = (720, 540)
DECK = [
    text(40, 470, "Search Methods", size=20)
    + text(60, 400, "Breadth first explores level by level"),
    text(40, 470, "Results", size=20) + picture(200, 100, 300, 250),
]


def test_a_pdf_is_the_material_only_when_no_latex_came_with_it(tmp_path: Path) -> None:
    make_pdf(tmp_path / "slides.pdf", DECK, size=SLIDE)
    assert list_main_files(tmp_path) == ["slides.pdf"]
    assert adapter_name_for("slides.pdf") == "pdf"
    # Beside LaTeX source a PDF is a figure or the compiled slides
    (tmp_path / "notes.tex").write_text("\\documentclass{article}\n", encoding="utf-8")
    assert "slides.pdf" not in list_main_files(tmp_path)


def _tagged_copy(
    tmp_path: Path, alt: str | None, decorative: bool = False, deck: list[str] = DECK
) -> Path:
    # The deck tagged once by the update, its figure described or marked decorative
    from a11y_pipeline.adapters.pdf.tagging import tag_document

    (tmp_path / "plain").mkdir()
    plain = make_pdf(tmp_path / "plain" / "deck.pdf", deck, size=SLIDE)
    adapter = get_adapter("pdf")
    bundle = Bundle.from_path(plain.parent)
    document = adapter.build_ir(bundle, adapter.preflight(bundle))
    figure = next(e for e in document.elements.values() if e.semantic_type == "figure")
    figure.accessibility.alt_text = alt
    figure.accessibility.decorative = decorative
    target = tmp_path / "tagged" / "deck.pdf"
    tag_document(plain, document, target)
    return target


def _figure(path: Path, known=None):
    from a11y_pipeline.runs.known_descriptions import restore_known_descriptions

    adapter = get_adapter("pdf")
    bundle = Bundle.from_path(path.parent)
    result = adapter.preflight(bundle)
    document = adapter.build_ir(bundle, result)
    if known:
        restore_known_descriptions(document, known)
    figure = next(e for e in document.elements.values() if e.semantic_type == "figure")
    return result, figure


def test_a_tagged_pdf_is_tagged_again_keeping_its_descriptions(tmp_path: Path) -> None:
    result, figure = _figure(_tagged_copy(tmp_path, "A professor's own chart of search costs."))
    assert result.ok and result.route == "tagged"
    assert [issue.code for issue in result.issues] == ["pdf_retagged"]
    # The author's description is kept as theirs
    assert figure.accessibility.alt_text == "A professor's own chart of search costs."
    assert figure.accessibility.locked


def test_a_description_an_earlier_run_wrote_can_be_improved(tmp_path: Path) -> None:
    from a11y_pipeline.runs.known_descriptions import EARLIER_DESCRIPTION, KnownDescription

    written = "A bar chart of search costs."
    known = {written: KnownDescription(written, None)}
    _, figure = _figure(_tagged_copy(tmp_path, written), known)
    assert figure.attrs[EARLIER_DESCRIPTION]
    assert not figure.accessibility.locked


def test_a_small_mark_tagged_as_decoration_stays_decorative(tmp_path: Path) -> None:
    logo = [DECK[0] + picture(600, 420, 100, 80)]
    _, figure = _figure(_tagged_copy(tmp_path, None, decorative=True, deck=logo))
    assert figure.accessibility.decorative and figure.accessibility.locked


def test_a_large_picture_tagged_as_decoration_is_described(tmp_path: Path) -> None:
    # Tools often mark every picture as decoration; a large one is likely to matter
    _, figure = _figure(_tagged_copy(tmp_path, None, decorative=True))
    assert not figure.accessibility.decorative
    assert figure.accessibility.status == "needs_description"
    assert figure.attrs["was_marked_decorative"]


def test_a_scanned_pdf_is_stopped_only_when_no_ocr_can_read_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    make_pdf(tmp_path / "scan.pdf", [picture(0, 0, 612, 792)])
    module = sys.modules["a11y_pipeline.adapters.pdf.preflight"]
    monkeypatch.setattr(module, "find_tesseract", lambda: None)
    result = get_adapter("pdf").preflight(Bundle.from_path(tmp_path))
    assert (result.ok, result.route) == (False, "scanned")
    monkeypatch.setattr(module, "find_tesseract", lambda: "ocr")
    result = get_adapter("pdf").preflight(Bundle.from_path(tmp_path))
    assert (result.ok, result.scanned_pages) == (True, [1])
    assert [issue.code for issue in result.issues] == ["pdf_ocr_pages"]


def test_a_pdf_run_returns_a_tagged_pdf_that_looks_the_same(tmp_path: Path) -> None:
    source = tmp_path / "in"
    source.mkdir()
    make_pdf(source / "deck.pdf", DECK, size=SLIDE)
    client = FakeModelClient({}, default_generator=_good_fake_response)
    done = run_to_folder(
        source, client, Settings(model_provider="fake"), effort="low", output_root=tmp_path / "out"
    )
    updated = done.folder.output_dir / "updated.pdf"
    assert compare_pdf_pixels(source / "deck.pdf", updated).identical
    manifest = json.loads((done.folder.root / "manifest.json").read_text())
    assert [output["path"] for output in manifest["outputs"]] == [
        "output/updated.pdf",
        "output/changes.txt",
    ]
    with pikepdf.open(updated) as pdf:
        roles = [str(node.S) for node in pdf.Root.StructTreeRoot.K[0].K]
        assert roles == ["/H1", "/P", "/H1", "/Figure"]
        assert str(pdf.Root.StructTreeRoot.K[0].K[-1].Alt).strip()
        assert str(pdf.docinfo.Title) == "Search Methods"
    assert done.stats.fidelity.value == pytest.approx(100.0)
