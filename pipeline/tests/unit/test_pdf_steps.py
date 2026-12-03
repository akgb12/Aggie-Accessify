from pathlib import Path

import pikepdf
from pdf_pages import make_pdf, picture, text

from a11y_pipeline.adapters import get_adapter
from a11y_pipeline.adapters.pdf.tagging import tag_document
from a11y_pipeline.bundle.bundle import Bundle
from a11y_pipeline.render.pixeldiff import compare_pdf_pixels

SLIDE = (720, 540)
TITLE = text(40, 470, "Search Methods", size=20)
FIRST = text(60, 400, "Breadth first explores level by level")
SECOND = text(60, 370, "Depth first follows one branch down")


def _document(folder: Path, pages: list[str], labels: list[str] | None = None):
    path = make_pdf(folder / "deck.pdf", pages, size=SLIDE)
    if labels is not None:
        with pikepdf.open(path, allow_overwriting_input=True) as pdf:
            nums = pikepdf.Array()
            for index, label in enumerate(labels):
                nums.extend([index, pikepdf.Dictionary(P=pikepdf.String(label))])
            pdf.Root.PageLabels = pikepdf.Dictionary(Nums=nums)
            pdf.save(path)
    adapter = get_adapter("pdf")
    bundle = Bundle.from_path(folder)
    return path, adapter.build_ir(bundle, adapter.preflight(bundle))


def _read(document) -> list[list[str]]:
    return [
        [str(document.elements[e].content.get("text", "")) for e in page.element_ids]
        for page in document.containers
    ]


def test_what_a_step_repeats_is_read_once_on_the_last_step(tmp_path: Path) -> None:
    steps = [TITLE + FIRST, TITLE + FIRST + SECOND, TITLE + text(60, 400, "Next topic")]
    path, document = _document(tmp_path, steps)
    assert _read(document) == [
        ["Search Methods"],
        [
            "Search Methods",
            "Breadth first explores level by level",
            "Depth first follows one branch down",
        ],
        ["Search Methods", "Next topic"],
    ]
    assert document.containers[0].attrs["step_repeats"] == 1
    target = tmp_path / "tagged.pdf"
    tag_document(path, document, target)
    assert compare_pdf_pixels(path, target).identical


def test_a_slide_that_changes_content_is_kept_unless_beamer_labels_it_one_slide(
    tmp_path: Path,
) -> None:
    # The next page keeps the title and a picture but replaces the text: a new slide
    pages = [
        TITLE + FIRST + picture(400, 100, 200, 150),
        TITLE + SECOND + picture(400, 100, 200, 150),
    ]
    (tmp_path / "a").mkdir()
    _, document = _document(tmp_path / "a", pages)
    assert len(document.containers[0].element_ids) == 3
    # The same pages labelled as steps of one slide: only the picture repeats
    (tmp_path / "b").mkdir()
    _, document = _document(tmp_path / "b", pages, labels=["4", "4"])
    kinds = [document.elements[e].semantic_type for e in document.containers[0].element_ids]
    assert kinds == ["heading", "paragraph"]
