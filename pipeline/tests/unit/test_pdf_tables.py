from pathlib import Path

import pikepdf
from pdf_pages import make_pdf, text

from a11y_pipeline.adapters.pdf.content import read_page
from a11y_pipeline.adapters.pdf.document import build_document
from a11y_pipeline.adapters.pdf.layout import analyze_document
from a11y_pipeline.adapters.pdf.tagging import tag_document
from a11y_pipeline.adapters.pdf.words import read_words
from a11y_pipeline.render.pixeldiff import compare_pdf_pixels

SLIDE = (720, 540)


def _row(y: float, cells: list[str], size: float = 12) -> str:
    # One table row drawn as TeX draws it: a single TJ whose kerns move each cell to its
    # column, 100 points apart (each glyph of the test font is half the font size wide)
    items = []
    for number, cell in enumerate(cells):
        if number:
            gap = 100 - len(cells[number - 1]) * size / 2
            items.append(str(round(-gap / size * 1000)))
        items.append(f"({cell})")
    return f"BT /F1 {size} Tf 100 {y} Td [{' '.join(items)}] TJ ET\n"


def _rule(y: float, left: float = 90, right: float = 420) -> str:
    return f"0.5 w {left} {y} m {right} {y} l S\n"


# A booktabs table: a rule above, one under the header row, one below
BOOKTABS = (
    text(40, 470, "Joint Distribution", size=20)
    + _rule(420)
    + _row(400, ["T", "W", "P"])
    + _rule(390)
    + _row(370, ["hot", "sun", "0.4"])
    + _row(350, ["hot", "rain", "0.1"])
    + _row(330, ["cold", "sun", "0.2"])
    + _rule(320)
)


def _analyze(tmp_path: Path, page: str):
    path = make_pdf(tmp_path / "doc.pdf", [page], size=SLIDE)
    with pikepdf.open(path) as pdf:
        pages = [read_page(p) for p in pdf.pages]
    layout = analyze_document(pages, read_words(path, [p.page_box for p in pages]))
    return path, pages, layout


def test_text_between_rules_in_columns_is_a_table_split_into_cells(tmp_path: Path) -> None:
    _, _, layout = _analyze(tmp_path, BOOKTABS)
    (page,) = layout.pages
    assert [block.role for block in page.blocks] == ["heading", "table"]
    table = page.blocks[1]
    assert (len(table.cells), len(table.cells[0]), table.header_rows) == (4, 3, 1)
    assert table.text.splitlines()[1] == "hot | sun | 0.4"
    # Each row is one run, split into its three strings with the kerns between them
    first_row = [cell[0][1:] for cell in table.cells[1]]
    assert first_row == [(0, 1), (2, 3), (4, -1)]


def test_a_grid_of_ruled_cells_is_a_table(tmp_path: Path) -> None:
    lines = "".join(_rule(y) for y in (420, 395, 370, 345)) + "".join(
        f"0.5 w {x} 345 m {x} 420 l S\n" for x in (90, 250, 420)
    )
    cells = "".join(
        text(x, y, word)
        for y, row in ((403, ("Method", "Cost")), (378, ("BFS", "high")), (353, ("DFS", "low")))
        for x, word in zip((100, 260), row, strict=True)
    )
    _, _, layout = _analyze(tmp_path, lines + cells)
    tables = [block for block in layout.pages[0].blocks if block.role == "table"]
    assert [(len(t.cells), len(t.cells[0])) for t in tables] == [(3, 2)]


def test_prose_between_two_rules_is_not_a_table(tmp_path: Path) -> None:
    page = (
        _rule(420)
        + text(100, 400, "Breadth first search explores the tree level by level")
        + text(100, 385, "and finds the shortest path in an unweighted graph")
        + _rule(370)
    )
    _, _, layout = _analyze(tmp_path, page)
    assert "table" not in [block.role for block in layout.pages[0].blocks]


def test_a_table_is_tagged_by_rows_and_cells_and_looks_the_same(tmp_path: Path) -> None:
    path, pages, layout = _analyze(tmp_path, BOOKTABS)
    document = build_document(layout, pages, "doc.pdf", "doc", {})
    target = tmp_path / "tagged.pdf"
    tag_document(path, document, target)
    assert compare_pdf_pixels(path, target).identical
    with pikepdf.open(target) as pdf:
        table = next(node for node in pdf.Root.StructTreeRoot.K[0].K if str(node.S) == "/Table")
        rows = [[str(cell.S)[1:] for cell in row.K] for row in table.K]
        assert rows == [["TH"] * 3] + [["TD"] * 3] * 3
        assert str(table.K[0].K[0].A.Scope) == "/Column"
        # Every cell holds its own marked text
        assert all(len(cell.K) == 1 for row in table.K for cell in row.K)
        operators = [str(i.operator) for i in pikepdf.parse_content_stream(pdf.pages[0])]
        assert operators.count("TJ") == 12


def test_a_boxed_equation_and_a_plot_s_guide_lines_are_not_tables(tmp_path: Path) -> None:
    sides = "0.5 w 90 320 m 90 420 l S 420 320 m 420 420 l S\n"
    boxed = _rule(420) + _row(400, ["h", "=", "sign"]) + _row(370, ["w", "+", "b"]) + _rule(320)
    (tmp_path / "box").mkdir()
    _, _, layout = _analyze(tmp_path / "box", boxed + sides)
    assert "table" not in [block.role for block in layout.pages[0].blocks]
    # A curve rising through two dashed guide lines and past them
    curve = "1 w 100 250 m 200 300 300 450 420 470 c S\n"
    (tmp_path / "plot").mkdir()
    _, _, layout = _analyze(tmp_path / "plot", boxed + curve)
    assert "table" not in [block.role for block in layout.pages[0].blocks]
