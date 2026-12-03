from pathlib import Path

import pikepdf
from pdf_pages import make_pdf, text

from a11y_pipeline.adapters import get_adapter
from a11y_pipeline.bundle.bundle import Bundle

SLIDE = (720, 540)


def _issues(folder: Path, pages: list[str], labels: list[str] | None = None, link=None):
    path = make_pdf(folder / "deck.pdf", pages, size=SLIDE)
    with pikepdf.open(path, allow_overwriting_input=True) as pdf:
        if labels is not None:
            nums = pikepdf.Array()
            for index, label in enumerate(labels):
                nums.extend([index, pikepdf.Dictionary(P=pikepdf.String(label))])
            pdf.Root.PageLabels = pikepdf.Dictionary(Nums=nums)
        if link is not None:
            annotation = pikepdf.Dictionary(
                Type=pikepdf.Name.Annot,
                Subtype=pikepdf.Name.Link,
                Rect=pikepdf.Array(link),
                A=pikepdf.Dictionary(S=pikepdf.Name.URI, URI=pikepdf.String("https://tamu.edu")),
            )
            pdf.pages[0].obj.Annots = pikepdf.Array([pdf.make_indirect(annotation)])
        pdf.save(path)
    adapter = get_adapter("pdf")
    bundle = Bundle.from_path(folder)
    return adapter.build_ir(bundle, adapter.preflight(bundle)).issues


def test_slides_sharing_a_title_are_reported_but_steps_of_one_slide_are_not(
    tmp_path: Path,
) -> None:
    def slide(words: str) -> str:
        return text(40, 470, "Examples", size=20) + text(60, 400, words)

    pages = [slide("Spam filtering"), slide("Face detection"), slide("Translation")]
    (tmp_path / "a").mkdir()
    issues = [i for i in _issues(tmp_path / "a", pages) if i.code == "duplicate_title"]
    assert [i.details["page"] for i in issues] == [1, 2, 3]
    # Labelled as two steps of one slide and then a second slide
    (tmp_path / "b").mkdir()
    issues = [
        i
        for i in _issues(tmp_path / "b", pages, labels=["1", "1", "2"])
        if i.code == "duplicate_title"
    ]
    assert [i.details["pages"] for i in issues] == [[1, 3], [1, 3]]


def test_a_link_that_reads_only_here_is_reported(tmp_path: Path) -> None:
    page = text(40, 470, "Resources", size=20) + text(60, 400, "Notes are") + text(130, 400, "here")
    issues = _issues(tmp_path, [page], link=[128, 395, 160, 412])
    assert [(i.code, i.details["text"]) for i in issues] == [("vague_link_text", "here")]


def test_faint_text_is_reported_and_left_as_it_looks(tmp_path: Path) -> None:
    from a11y_pipeline.render.pixeldiff import compare_pdf_pixels

    page = (
        text(40, 470, "Results", size=20)
        + "q BT 0.85 g /F1 14 Tf 60 400 Td (Pale grey words on white) Tj ET Q\n"
        + text(60, 360, "Dark words are fine", size=14)
    )
    path = make_pdf(tmp_path / "deck.pdf", [page], size=SLIDE)
    adapter = get_adapter("pdf")
    bundle = Bundle.from_path(tmp_path)
    document = adapter.build_ir(bundle, adapter.preflight(bundle))
    written = adapter.write_back(
        bundle, document, tmp_path / "out", tmp_path / "changes.txt", tmp_path / "v", path, 60
    )
    faint = [issue for issue in written.issues if issue.code == "low_contrast"]
    assert len(faint) == 1 and faint[0].details["page"] == 1
    assert "Pale" in faint[0].message and "Dark" not in faint[0].message
    assert compare_pdf_pixels(path, tmp_path / "out" / "deck.pdf").identical
