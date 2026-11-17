import json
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


def test_an_already_tagged_pdf_is_stopped_with_a_clear_reason(tmp_path: Path) -> None:
    path = make_pdf(tmp_path / "tagged.pdf", DECK, size=SLIDE)
    with pikepdf.open(path, allow_overwriting_input=True) as pdf:
        pdf.Root.StructTreeRoot = pdf.make_indirect(
            pikepdf.Dictionary(Type=pikepdf.Name.StructTreeRoot)
        )
        pdf.save(path)
    result = get_adapter("pdf").preflight(Bundle.from_path(tmp_path))
    assert not result.ok
    assert result.route == "tagged"
    assert [issue.code for issue in result.issues] == ["pdf_already_tagged"]


def test_a_scanned_pdf_with_no_text_is_stopped(tmp_path: Path) -> None:
    make_pdf(tmp_path / "scan.pdf", [picture(0, 0, 612, 792)])
    result = get_adapter("pdf").preflight(Bundle.from_path(tmp_path))
    assert (result.ok, result.route) == (False, "scanned")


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
