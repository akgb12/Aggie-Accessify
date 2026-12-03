import codecs
import json
from pathlib import Path

from a11y_pipeline.adapters import adapter_name_for
from a11y_pipeline.adapters.markdown.parser import parse_markdown
from a11y_pipeline.adapters.text.parser import parse_text
from a11y_pipeline.adapters.text.writer import write_text_markdown
from a11y_pipeline.bundle.mainfile import list_main_files
from a11y_pipeline.bundle.text_decode import decode_text
from a11y_pipeline.capabilities.base import FigureDescriptionInput
from a11y_pipeline.capabilities.document_outline import DocumentOutlineCapability
from a11y_pipeline.cli import _good_fake_response
from a11y_pipeline.config import Settings
from a11y_pipeline.evaluation.html_checks import check_html
from a11y_pipeline.models.fake import FakeModelClient
from a11y_pipeline.runs.folder import run_to_folder

NOTES = """CSCE 421: Machine Learning
==========================

Instructor: Dr. Jane Smith
Office: HRBB 301

COURSE DESCRIPTION

This course introduces the fundamental ideas of machine learning, from
linear models to neural networks. Students will implement each method
and evaluate it on real data sets, with an emphasis on why the methods
work and when they fail in practice on the problems we study.

Grading
-------

Component       Weight
Homework        40%
Final project   60%

1. Introduction

The cost is $J(\\theta) = \\sum_i (y_i - h(x_i))^2$ and late work costs $25.

  - Linear regression
      * normal equations
  - Neural networks

Policies:
a) Late work loses 10% per day.
b) No work is accepted after a week.

    +--------+      +---------+
    | Input  | ---> | Model   |
    +--------+      +---------+

    def predict(x):
        return w @ x + b

> Learning is not attained by chance.
> -- Abigail Adams
"""


def _elements(document):
    return [
        document.elements[e]
        for c in document.containers
        for e in c.element_ids
        if document.elements[e].subtype != "document_outline"
    ]


def test_text_is_decoded_whatever_it_was_saved_as() -> None:
    words = "Café – “notes”"
    assert decode_text(words.encode("utf-8")).text == words  # type: ignore[union-attr]
    utf16 = codecs.BOM_UTF16_LE + words.encode("utf-16-le")
    assert decode_text(utf16).text == words  # type: ignore[union-attr]
    assert decode_text(words.encode("cp1252")).text == words  # type: ignore[union-attr]
    # UTF-8 read as Windows-1252 and saved again is put back
    garbled = decode_text("don’t".encode().decode("cp1252").encode("utf-8"))
    assert garbled is not None and garbled.text == "don’t" and garbled.repaired
    assert decode_text(b"\x00\x01binary\x02") is None


def test_plain_text_structure_is_read_from_how_it_is_typed() -> None:
    document = parse_text(NOTES, "notes.txt")
    shape = [
        (e.semantic_type, e.subtype, str(e.content.get("text", ""))[:20])
        for e in _elements(document)
    ]
    assert shape == [
        ("heading", None, "CSCE 421: Machine Le"),
        ("paragraph", None, "Instructor: Dr. Jane"),
        ("paragraph", None, "Office: HRBB 301"),
        ("paragraph", None, "COURSE DESCRIPTION"),
        ("paragraph", None, "This course introduc"),
        ("heading", None, "Grading"),
        ("table", None, "Component | Weight\nH"),
        ("list_item", None, "Introduction"),
        ("paragraph", None, "The cost is $J(\\thet"),
        ("list_item", None, "Linear regression"),
        ("list_item", None, "normal equations"),
        ("list_item", None, "Neural networks"),
        ("paragraph", None, "Policies:"),
        ("list_item", None, "a) Late work loses 1"),
        ("list_item", None, "b) No work is accepte"[:20]),
        ("figure", "text_drawing", ""),
        ("paragraph", "code", "def predict(x):\n    "),
        ("paragraph", None, "Learning is not atta"),
    ]
    levels = [e.attrs["level"] for e in _elements(document) if e.semantic_type == "heading"]
    assert levels == [1, 2]
    # Lines that may be headings go to the outline step with how they look
    outline = next(e for e in document.elements.values() if e.subtype == "document_outline")
    capitals = next(e for e in _elements(document) if e.content.get("text") == "COURSE DESCRIPTION")
    assert capitals.id in outline.attrs["candidates"]
    assert capitals.attrs["features"]["capitals"] and capitals.attrs["features"]["line_on_its_own"]
    numbered = next(e for e in _elements(document) if e.content.get("text") == "Introduction")
    assert numbered.attrs["features"]["numbered"] == "1."


def test_the_markdown_reads_back_as_exactly_the_text() -> None:
    document = parse_text(NOTES, "notes.txt")
    for element in _elements(document):
        if element.content.get("text") in {"COURSE DESCRIPTION", "Introduction"}:
            element.attrs["outline_level"] = 2
        if element.semantic_type == "figure":
            element.accessibility.alt_text = "An arrow from an Input box to a Model box"
            element.accessibility.status = "model_generated"
    written = write_text_markdown(NOTES, document)
    assert written.issues == []
    assert "## COURSE DESCRIPTION" in written.text and "## 1. Introduction" in written.text
    assert "| Component | Weight |" in written.text
    assert "$J(\\theta) = \\sum_i (y_i - h(x_i))^2$" in written.text and "\\$25" in written.text
    assert "Instructor: Dr. Jane Smith\\\nOffice: HRBB 301" in written.text
    assert "Diagram: An arrow from an Input box to a Model box\n\n```text-diagram" in written.text


def test_characters_that_mean_something_in_markdown_stay_text() -> None:
    hostile = (
        "Notes on symbols and marks that Markdown would otherwise read as formatting here.\n\n"
        "Then # not a heading, *not bold*, _not em_, `not code`, <b>not html</b>, [not](a link)\n"
        "then - not a list, 1) not a list, > not a quote, | not | a table |, ~~not struck~~\n"
        "then &amp; stays, 50%% stays, ==not marked==, [[not a link]], ending ^abc123\n"
        "then 1. not a list either, and \\ a backslash, a_b_c, $not maths$, snake_case\n"
    )
    document = parse_text(hostile, "marks.txt")
    written = write_text_markdown(hostile, document)
    assert written.issues == []
    again = parse_markdown(written.text, "marks.md", set())
    texts = " ".join(
        str(e.content.get("text", ""))
        for e in again.elements.values()
        if e.semantic_type == "paragraph"
    )
    assert " ".join(texts.split()) == " ".join(hostile.split())


def test_a_text_run_returns_markdown_and_an_accessible_page(tmp_path: Path) -> None:
    source = tmp_path / "in"
    source.mkdir()
    (source / "notes.txt").write_text(NOTES, encoding="utf-8")
    (source / "LICENSE.txt").write_text("MIT License\n", encoding="utf-8")
    assert list_main_files(source) == ["notes.txt"]
    assert adapter_name_for("notes.txt") == "text"
    client = FakeModelClient({}, default_generator=_good_fake_response)
    done = run_to_folder(
        source, client, Settings(model_provider="fake"), effort="low", output_root=tmp_path / "out"
    )
    manifest = json.loads((done.folder.root / "manifest.json").read_text())
    assert [o["path"] for o in manifest["outputs"]] == [
        "output/updated.md",
        "output/updated.html",
        "output/changes.txt",
    ]
    page = (done.folder.output_dir / "updated.html").read_text(encoding="utf-8")
    assert all(check_html(page).values())
    # The drawing is read from its description, not character by character
    assert '<pre class="diagram" aria-hidden="true">' in page
    assert done.stats.fidelity.value == 100.0
    # The upload itself is left as it was
    assert (done.folder.output_dir / "updated_project" / "notes.txt").read_text() == NOTES


def test_tables_are_read_however_their_columns_are_marked() -> None:
    # pandoc's ruler of dashes, with centred and empty cells
    ruled = "  Index   Age    Owner\n------- ------ -------\n   1     0.05     0\n   2     0.58\n"
    (table,) = [e for e in _elements(parse_text(ruled, "t.txt")) if e.semantic_type == "table"]
    assert table.attrs["rows"] == [["Index", "Age", "Owner"], ["1", "0.05", "0"], ["2", "0.58", ""]]
    assert table.attrs["headers"] == "first_row"
    tabs = "Name\tGrade\tLetter\nAda\t95\tA\nAlan Turing\t88\tB\n"
    (table,) = [e for e in _elements(parse_text(tabs, "t.txt")) if e.semantic_type == "table"]
    assert table.attrs["rows"][2] == ["Alan Turing", "88", "B"]
    # Labels and their values: each label heads its row
    labels = (
        "Name           Yi Zhou\nEmail          yi.zhou@tamu.edu\nOffice hours   Tuesday, 2pm\n"
    )
    document = parse_text(labels, "t.txt")
    (table,) = [e for e in _elements(document) if e.semantic_type == "table"]
    assert table.attrs["headers"] == "first_column"
    written = write_text_markdown(labels, document)
    assert '<th scope="row">Office hours</th><td>Tuesday, 2pm</td>' in written.text
    # A command's synopsis and slide columns of bullets are not tables
    synopsis = "     find [-H | -L | -P] [-f path] path\n     find [-H | -L | -P] -f path\n"
    assert not [e for e in _elements(parse_text(synopsis, "t.txt")) if e.semantic_type == "table"]


def test_maths_is_never_taken_for_a_drawing_or_for_text() -> None:
    notes = (
        "The loss is\n\n"
        "\\ell_{\\text{hinge}}(\\bm{w};\\bm{x},y)\n    =\n\\max\\{0,1-yh_{\\bm{w}}(\\bm{x})\\}.\n\n"
        "We want $$\\bm{w}^\\star = \\operatorname*{arg\\,max}_{\\bm{w}} \\prod_{i=1}^n\n"
        "\\mathbb{P}(y_i\\mid \\bm{x}_i;\\bm{w}).$$ which is the estimate.\n\n"
        "            [root]\n           /      \\\n      [left]      [right]\n"
        "      /    \\       /    \\\n   [a]    [b]   [c]    [d]\n"
    )
    elements = _elements(parse_text(notes, "m.txt"))
    kinds = [(e.semantic_type, e.subtype) for e in elements]
    assert kinds == [
        ("paragraph", None),
        ("formula", None),
        ("paragraph", None),
        ("figure", "text_drawing"),
    ]
    written = write_text_markdown(notes, parse_text(notes, "m.txt"))
    # Maths wrapped over two lines of a sentence stays maths
    assert "We want $\\bm{w}^\\star" in written.text


def test_pages_stray_symbols_and_long_files_are_read_whole() -> None:
    # A page break ends a block; a symbol pdftotext could not name is dropped
    pdf_text = "Last line of a slide\n\x0cNext Slide Title\n\nSome words \x01here.\n"
    decoded = decode_text(pdf_text.encode())
    assert decoded is not None and "\x01" not in decoded.text
    elements = _elements(parse_text(decoded.text, "p.txt"))
    assert [e.content["text"] for e in elements][:2] == ["Last line of a slide", "Next Slide Title"]
    # Abbreviations do not end a heading's sentence
    title = parse_text("ML vs. Humans\n\nMachines and people compared on many tasks.\n", "v.txt")
    assert [e for e in _elements(title) if e.attrs.get("heading_like")]
    # In a long file the headings that look most like headings reach the outline step
    lines = "\n\n".join([f"Option {n}" for n in range(400)] + ["ENVIRONMENT", "Text here."])
    long = parse_text(lines, "l.txt")
    outline = next(e for e in long.elements.values() if e.subtype == "document_outline")
    kept = {str(long.elements[e].content["text"]) for e in outline.attrs["candidates"]}
    assert "ENVIRONMENT" in kept and len(kept) == 300


def test_the_outline_answer_has_room_for_every_line() -> None:
    capability = DocumentOutlineCapability(FakeModelClient({}))
    lines = [{"id": f"slide_01/paragraph_{n:03d}", "text": f"Slide {n}"} for n in range(185)]
    request = capability.build_request(
        FigureDescriptionInput(
            element_id="slide_01/unknown_01",
            subtype="document_outline",
            image_png=b"",
            source_code=None,
            visible_labels=[],
            slide_title=None,
            nearby_text=[],
            outline={"lines": lines, "foreign_runs": [], "needs_title": False},
        )
    )
    # A level for each of 185 lines, at about eighteen tokens each, fits
    assert request.max_tokens >= 185 * 18 + 500
