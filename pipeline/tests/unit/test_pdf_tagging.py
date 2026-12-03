from pathlib import Path

import pikepdf
from pdf_pages import box, make_pdf, picture, text

from a11y_pipeline.adapters.pdf.content import read_page
from a11y_pipeline.adapters.pdf.document import build_document
from a11y_pipeline.adapters.pdf.layout import analyze_document
from a11y_pipeline.adapters.pdf.tagging import tag_document
from a11y_pipeline.adapters.pdf.words import read_words
from a11y_pipeline.render.pixeldiff import compare_pdf_pixels

SLIDE = (720, 540)
DECK = (
    text(40, 470, "Search Methods", size=20)
    + box(60, 402, 5, 5)
    + text(80, 400, "Breadth first")
    + box(80, 372, 5, 5)
    + text(100, 370, "Uses a queue")
    + box(60, 342, 5, 5)
    + text(80, 340, "Depth first")
    + picture(400, 100, 250, 200)
    + "0 0 720 3 re f\n"  # a rule along the bottom, decoration
)


def _document(tmp_path: Path, content: str = DECK):
    source = make_pdf(tmp_path / "deck.pdf", [content], size=SLIDE)
    with pikepdf.open(source) as pdf:
        pages = [read_page(page) for page in pdf.pages]
    layout = analyze_document(pages, read_words(source, [page.page_box for page in pages]))
    return source, build_document(layout, pages, "deck.pdf", "doc", {})


def _tree(pdf: pikepdf.Pdf) -> list[tuple[int, str]]:
    # Structure roles in document order, with their depth below Document
    found: list[tuple[int, str]] = []

    def walk(node, depth):
        found.append((depth, str(node.S)[1:]))
        for kid in node.get("/K", []):
            if isinstance(kid, pikepdf.Dictionary) and "/S" in kid:
                walk(kid, depth + 1)

    walk(pdf.Root.StructTreeRoot.K[0], 0)
    return found


def _describe(document) -> None:
    for element in document.elements.values():
        if element.semantic_type == "figure":
            element.accessibility.alt_text = "A bar chart of search costs."
            element.accessibility.status = "model_generated"


def test_the_tagged_pdf_looks_exactly_the_same(tmp_path: Path) -> None:
    source, document = _document(tmp_path)
    _describe(document)
    tag_document(source, document, tmp_path / "tagged.pdf")
    assert compare_pdf_pixels(source, tmp_path / "tagged.pdf").identical


def test_every_drawn_piece_is_content_or_decoration(tmp_path: Path) -> None:
    source, document = _document(tmp_path)
    _describe(document)
    tag_document(source, document, tmp_path / "tagged.pdf")
    with pikepdf.open(tmp_path / "tagged.pdf") as pdf:
        pieces = read_page(pdf.pages[0]).pieces
        assert all(piece.mcid is not None or piece.tag == "/Artifact" for piece in pieces)
        assert pdf.Root.MarkInfo.Marked
        assert str(pdf.Root.Lang) == "en-US"


def test_the_structure_follows_the_reading_order_with_nested_lists(tmp_path: Path) -> None:
    source, document = _document(tmp_path)
    _describe(document)
    tag_document(source, document, tmp_path / "tagged.pdf")
    with pikepdf.open(tmp_path / "tagged.pdf") as pdf:
        assert _tree(pdf) == [
            (0, "Document"),
            (1, "H1"),
            (1, "L"),
            (2, "LI"),
            (3, "LBody"),
            (4, "L"),
            (5, "LI"),
            (6, "LBody"),
            (2, "LI"),
            (3, "LBody"),
            (1, "Figure"),
        ]
        figure = pdf.Root.StructTreeRoot.K[0].K[-1]
        assert str(figure.Alt) == "A bar chart of search costs."
        # Each marked identifier on the page leads back to its element
        parents = pdf.Root.StructTreeRoot.ParentTree.Nums[1]
        assert len(parents) == sum(1 for p in read_page(pdf.pages[0]).pieces if p.mcid is not None)


def test_a_figure_judged_decorative_is_skipped(tmp_path: Path) -> None:
    source, document = _document(tmp_path)
    figure = next(e for e in document.elements.values() if e.semantic_type == "figure")
    figure.accessibility.decorative_suggested = True
    figure.accessibility.status = "model_generated"
    tag_document(source, document, tmp_path / "tagged.pdf")
    with pikepdf.open(tmp_path / "tagged.pdf") as pdf:
        assert "Figure" not in [role for _, role in _tree(pdf)]


def test_a_figure_without_a_description_is_reported_not_made_up(tmp_path: Path) -> None:
    source, document = _document(tmp_path)
    result = tag_document(source, document, tmp_path / "tagged.pdf")
    assert [issue.code for issue in result.issues] == ["alt_missing"]
    with pikepdf.open(tmp_path / "tagged.pdf") as pdf:
        assert str(pdf.Root.StructTreeRoot.K[0].K[-1].Alt) == "Figure on page 1"


def test_repairs_pdf_ua_asks_for_change_nothing_drawn(tmp_path: Path) -> None:
    source, document = _document(tmp_path)
    with pikepdf.open(source, allow_overwriting_input=True) as pdf:
        # An unnamed optional content setting, a font character list, and a comment
        pdf.Root.OCProperties = pikepdf.Dictionary(
            OCGs=pikepdf.Array(), D=pikepdf.Dictionary(Order=pikepdf.Array())
        )
        pdf.make_indirect(
            pikepdf.Dictionary(Type=pikepdf.Name.FontDescriptor, CIDSet=pdf.make_stream(b"\xff"))
        )
        comment = pikepdf.Dictionary(
            Type=pikepdf.Name.Annot, Subtype=pikepdf.Name.Text, Rect=[10, 10, 30, 30]
        )
        pdf.pages[0].obj.Annots = pdf.make_indirect(pikepdf.Array([pdf.make_indirect(comment)]))
        pdf.save(source)
    target = tmp_path / "tagged.pdf"
    tag_document(source, document, target)
    with pikepdf.open(target) as pdf:
        assert str(pdf.Root.OCProperties.D.Name) == "Default"
        assert not any(
            isinstance(item, pikepdf.Dictionary) and "/CIDSet" in item for item in pdf.objects
        )
        annotation = pdf.pages[0].obj.Annots[0]
        assert str(annotation.Contents) == "Text annotation"
        assert "/StructParent" in annotation
        assert (1, "Annot") in _tree(pdf)
    assert compare_pdf_pixels(source, target).identical
