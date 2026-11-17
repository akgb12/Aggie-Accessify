from pathlib import Path

import pikepdf
from pdf_pages import box, make_pdf, picture, text

from a11y_pipeline.adapters.pdf.content import read_page
from a11y_pipeline.adapters.pdf.layout import analyze_document
from a11y_pipeline.adapters.pdf.words import read_words

SLIDE = (720, 540)


def _layout(tmp_path: Path, pages: list[str], size=SLIDE):
    path = make_pdf(tmp_path / "doc.pdf", pages, size=size)
    with pikepdf.open(path) as pdf:
        content = [read_page(page) for page in pdf.pages]
    return analyze_document(content, read_words(path, [page.page_box for page in content]))


def _roles(page) -> list[tuple[str, str]]:
    return [(block.role, block.text) for block in page.blocks]


def test_a_slide_reads_title_then_its_bullets(tmp_path: Path) -> None:
    slide = (
        text(40, 470, "Search Methods", size=20)
        + "BT /F1 12 Tf 60 400 Td (\xb7) Tj ET\n"
        + text(80, 400, "Breadth first")
        + "BT /F1 12 Tf 60 370 Td (\xb7) Tj ET\n"
        + text(80, 370, "Depth first")
    )
    (page,) = _layout(tmp_path, [slide]).pages
    assert [role for role, _ in _roles(page)] == ["heading", "list_item", "list_item"]
    title, first, second = page.blocks
    assert page.title_id == title.id and title.level == 1
    assert first.list_id == second.list_id and first.level == 1


def test_a_small_drawn_mark_before_a_line_starts_a_list_item(tmp_path: Path) -> None:
    slide = text(40, 470, "Steps", size=20) + box(60, 402, 5, 5) + text(80, 400, "Read the input")
    (page,) = _layout(tmp_path, [slide]).pages
    item = page.blocks[1]
    assert item.role == "list_item"
    # The mark is part of the item, so it is tagged with it and not read on its own
    assert len(item.pieces) == 2


def test_text_repeated_at_the_foot_of_every_page_is_decoration(tmp_path: Path) -> None:
    pages = [
        text(40, 300, f"Body {n}") + text(40, 20, f"CSCE 421 Page {n}", size=8) for n in range(1, 5)
    ]
    layout = _layout(tmp_path, pages)
    for page in layout.pages:
        assert [text for _, text in _roles(page)] == [page.blocks[0].text]
        assert page.blocks[0].text.startswith("Body")
        assert page.artifacts


def test_a_picture_is_a_figure_with_its_labels_and_a_page_background_is_not(
    tmp_path: Path,
) -> None:
    slide = (
        picture(0, 0, 720, 540)  # the slide's background
        + text(40, 470, "Results", size=20)
        + picture(200, 100, 300, 250)
        + text(300, 200, "Accuracy", size=10)
    )
    (page,) = _layout(tmp_path, [slide]).pages
    heading, figure = page.blocks
    assert (heading.role, figure.role) == ("heading", "figure")
    assert figure.labels == ["Accuracy"]
    assert 0 in page.artifacts


def test_boxes_joined_by_an_arrow_are_one_diagram(tmp_path: Path) -> None:
    # Two boxes with short labels and a line between them that touches both
    outline = "{x} {y} 80 40 re S\n"
    slide = (
        text(40, 470, "Pipeline", size=20)
        + outline.format(x=100, y=200)
        + text(115, 215, "Input")
        + outline.format(x=300, y=200)
        + text(315, 215, "Model")
        + "180 220 m 300 220 l S\n"
    )
    (page,) = _layout(tmp_path, [slide]).pages
    figures = [block for block in page.blocks if block.role == "figure"]
    assert len(figures) == 1
    assert sorted(figures[0].labels) == ["Input", "Model"]


def test_a_centred_line_in_a_math_font_is_a_formula(tmp_path: Path) -> None:
    page_text = text(72, 700, "The loss is") + text(280, 650, "L=xy+z", font="F2")
    (page,) = _layout(tmp_path, [page_text], size=(612, 792)).pages
    assert [role for role, _ in _roles(page)] == ["paragraph", "formula"]


def test_a_superscript_stays_on_its_line(tmp_path: Path) -> None:
    slide = text(40, 470, "Outline", size=20) + text(40, 400, "Day 1") + text(78, 406, "st", size=7)
    (page,) = _layout(tmp_path, [slide]).pages
    assert [text for _, text in _roles(page)] == ["Outline", "Day 1 st"]


def test_larger_headings_rank_higher_without_skipping_a_level(tmp_path: Path) -> None:
    pages = [
        text(72, 700, "Chapter One", size=24) + text(72, 600, "Body text here"),
        text(72, 700, "A Section", size=16) + text(72, 600, "More body text"),
    ]
    layout = _layout(tmp_path, pages, size=(612, 792))
    levels = [
        (b.text, b.level) for page in layout.pages for b in page.blocks if b.role == "heading"
    ]
    assert levels == [("Chapter One", 1), ("A Section", 2)]


def test_rows_of_spaced_cells_are_flagged_as_a_possible_table(tmp_path: Path) -> None:
    rows = ""
    for row, cells in enumerate(
        [("Index", "Age", "Income"), ("1", "24", "45000"), ("2", "34", "56000")]
    ):
        rows += "".join(
            text(72 + 120 * column, 600 - 20 * row, cell) for column, cell in enumerate(cells)
        )
    (page,) = _layout(tmp_path, [text(72, 700, "Data") + rows], size=(612, 792)).pages
    assert "table" in page.review_reasons


def test_nothing_drawn_off_the_page_is_read(tmp_path: Path) -> None:
    slide = text(40, 470, "Visible", size=20) + text(2000, 2000, "Hidden overlay")
    (page,) = _layout(tmp_path, [slide]).pages
    assert [text for _, text in _roles(page)] == ["Visible"]
