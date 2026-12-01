import base64
import io
import json
from pathlib import Path

from PIL import Image

from a11y_pipeline.adapters import adapter_name_for
from a11y_pipeline.adapters.html import HtmlAdapter
from a11y_pipeline.adapters.html.css import Styles
from a11y_pipeline.adapters.html.parser import parse_html
from a11y_pipeline.adapters.html.source import decode_page, encode_page, read_page
from a11y_pipeline.adapters.html.writer import verify_html, write_html
from a11y_pipeline.bundle.bundle import Bundle
from a11y_pipeline.bundle.mainfile import list_main_files
from a11y_pipeline.cli import _good_fake_response
from a11y_pipeline.config import Settings
from a11y_pipeline.evaluation.html_checks import check_html
from a11y_pipeline.ir.models import DocumentIR
from a11y_pipeline.models.fake import FakeModelClient
from a11y_pipeline.runs.folder import run_to_folder


def _png() -> str:
    image = Image.new("RGB", (40, 30), "white")
    for x in range(10, 30):
        image.putpixel((x, 15), (200, 0, 0))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")


PAGE = f"""<!DOCTYPE html>\r
<HTML>\r
<head>\r
<meta charset="utf-8">\r
<meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1">\r
<style>\r
body {{ color: #333; }}\r
.faint {{ color: #bbbbbb }}\r
.title {{ font-size: 24px; font-weight: bold }}\r
</style>\r
</head>\r
<BODY>\r
<p class="title">CSCE 421: Machine Learning</p>\r
<p>Welcome. The course meets twice a week<br>in HRBB 113.\r
<p class=faint>Homework counts for 40 percent.</p>\r
<h3>Schedule</h3>\r
<table border=1>\r
<tr><th>Week<th>Topic\r
<tr><td>1<td>Introduction\r
</table>\r
<img src="data:image/png;base64,{_png()}" width=200>\r
<p>Slides are <a href="slides.pdf">here</a>.</p>\r
</BODY>\r
</HTML>\r
"""


def _described(ir: DocumentIR) -> DocumentIR:
    # What a run decides: each picture described, each line shown as a heading given a level
    for element in ir.elements.values():
        if (
            element.semantic_type == "figure"
            and element.accessibility.status == "needs_description"
        ):
            element.accessibility.alt_text = "A red line across a white square."
            element.accessibility.status = "model_generated"
        if element.attrs.get("heading_like"):
            element.attrs["outline_level"] = 1
    return ir


def test_a_page_is_read_the_way_a_browser_forgives_it() -> None:
    source = "<ul><li>one<li>two</ul><table><tr><td>1<td>2<tr><td>3</table><p>a<p>b<div/>c</div>"
    page = read_page(source)
    tags = [(node.tag, node.parent.tag if node.parent else "") for node in page.nodes]
    assert tags == [
        ("ul", "#document"), ("li", "ul"), ("li", "ul"), ("table", "#document"),
        ("tr", "table"), ("td", "tr"), ("td", "tr"), ("tr", "table"), ("td", "tr"),
        ("p", "#document"), ("p", "#document"), ("div", "#document"),
    ]  # fmt: skip
    # Each start tag is found where it is written
    second = page.nodes[2]
    assert source[second.start : second.start_end] == "<li>"


def test_colours_follow_the_page_s_style_rules() -> None:
    source = (
        "<style>p { color: #111 } .note > p { color: #555 !important } p:hover { color: red }"
        " .pic { background: url(a.png) #fff }</style>"
        '<body bgcolor="#ffffff"><div class=note><p style="color: #777">a</p></div>'
        '<font color="#aaa" size=5>b</font><div class=pic><p>c</p></div></body>'
    )
    page = read_page(source)
    styles = Styles(page)
    first, font, last = (n for n in page.nodes if n.tag in {"p", "font"})
    assert styles.style(first).colour[:3] == (85, 85, 85)
    assert styles.style(font).colour[:3] == (170, 170, 170)
    assert styles.style(font).font_px == 24.0
    # Text on a picture has no background that can be known
    assert styles.style(last).background is None


def test_faint_text_is_made_readable_where_its_colour_is_written() -> None:
    ir = parse_html(PAGE, "page.html", set())
    (fix,) = json.loads(ir.metadata["colour_fixes"])
    assert fix["old"] == "#bbbbbb"
    assert fix["ratio_after"] >= 4.5
    # Text left in the browser's own colours on a dark background gets a readable colour where
    # the background is set, and a link gets its own
    dark = (
        "<style>body { background: #222 }</style><body><p>Hello there</p><a href=x>Notes</a></body>"
    )
    ir = parse_html(dark, "d.html", set())
    body, link = json.loads(ir.metadata["colour_fixes"])
    assert body["new"].startswith(' style="color: #') and link["new"].startswith(' style="color: #')
    written = write_html(dark, ir, "", "en").text
    assert check_html(written) and "low_contrast" not in [issue.code for issue in ir.issues]


def test_fixes_are_written_into_their_tags_and_nothing_else() -> None:
    ir = _described(parse_html(PAGE, "page.html", set()))
    written = write_html(PAGE, ir, "CSCE 421: Machine Learning", "en")
    fixes = json.loads(ir.metadata["colour_fixes"])
    assert "wrap_main_content" in [operation.operation for operation in written.operations]
    assert verify_html(PAGE, written.text, fixes, wrapped=True) == []
    changed = [
        line
        for line in written.diff.splitlines()
        if line.startswith("+") and not line.startswith("+++")
    ]
    assert '+<HTML lang="en">' in changed
    assert (
        '+<p class="title" role="heading" aria-level="1">CSCE 421: Machine Learning</p>' in changed
    )
    assert '+<tr><th scope="col">Week<th scope="col">Topic' in changed
    assert any('alt="A red line across a white square."' in line for line in changed)
    assert any(".faint { color: #" in line for line in changed)
    assert any('content="width=device-width, initial-scale=1"' in line for line in changed)
    # Every line not fixed is byte for byte as it was, line endings included
    assert written.text.count("\r\n") == PAGE.count("\r\n")
    checks = check_html(written.text)
    assert checks["language"] and checks["title"] and checks["one_top_heading"]
    assert checks["heading_order"] and checks["image_alt"] and checks["header_scope"]
    assert checks["zoom_allowed"] and checks["main_landmark"]


def test_a_change_to_what_the_page_says_is_caught() -> None:
    edited = PAGE.replace("twice a week", "once a week")
    (issue,) = verify_html(PAGE, edited, [])
    assert issue.code == "content_changed"
    assert verify_html(PAGE, PAGE.replace("<p>Welcome", '<p class="x">Welcome'), [])


def test_headings_keep_their_look_and_get_the_right_level() -> None:
    source = "<h1>Course</h1><h4>Week one</h4><p>Text.</p>"
    ir = parse_html(source, "h.html", set())
    written = write_html(source, ir, "", "")
    assert '<h4 aria-level="2">Week one</h4>' in written.text
    assert check_html(written.text)["heading_order"]


def test_a_page_s_only_top_heading_heads_it() -> None:
    # make4ht and Canvas start a page at <h2>; with no other heading at that level it heads the page
    source = "<h2>Homework 3</h2><p>Due Friday.</p><h3>Problem 1</h3><h3>Problem 2</h3>"
    written = write_html(source, parse_html(source, "h.html", set()), "", "").text
    assert '<h2 aria-level="1">Homework 3</h2>' in written
    assert '<h3 aria-level="2">Problem 1</h3>' in written
    # Two headings at the top level are sections, so neither heads the page
    sections = "<h2>Part A</h2><p>a</p><h2>Part B</h2>"
    assert (
        "aria-level" not in write_html(sections, parse_html(sections, "s.html", set()), "", "").text
    )


def test_a_pdf_figure_pandoc_embeds_is_described_and_named() -> None:
    source = '<p>Text.</p><embed role="img" src="data:application/pdf;base64,JVBERi0=" />'
    ir = parse_html(source, "p.html", set())
    (figure,) = [e for e in ir.elements.values() if e.semantic_type == "figure"]
    assert figure.attrs["kind"] == "application/pdf"
    assert figure.accessibility.status == "needs_description"
    figure.accessibility.alt_text = "A decision tree."
    figure.accessibility.status = "model_generated"
    written = write_html(source, ir, "", "").text
    assert (
        '<embed role="img" src="data:application/pdf;base64,JVBERi0="'
        ' aria-label="A decision tree." />' in written
    )


def test_tables_say_whether_they_hold_data() -> None:
    source = (
        "<table><tr><td><h2>Menu</h2><td><p>Main text of the page.</p></table>"
        "<table><tr><td>Name<td>Grade<tr><td>Ada<td>A</table>"
    )
    ir = parse_html(source, "t.html", set())
    layout, data = (e for e in ir.elements.values() if e.semantic_type == "table")
    assert layout.attrs["mark_layout"] and not data.attrs["layout"]
    # A layout table's cells are the page's own text: a bold line there may be a heading
    page = "<table><tr><td><a href=a>Home</a><td><p><b>Announcements</b><p>Exam on Friday.</table>"
    ir_page = parse_html(page, "o.html", set())
    assert [
        e.content["text"] for e in ir_page.elements.values() if e.attrs.get("heading_like")
    ] == ["Announcements"]
    assert any(issue.code == "table_without_headers" for issue in ir.issues)
    written = write_html(source, ir, "", "")
    assert '<table role="presentation">' in written.text
    assert check_html(written.text).get("table_headers") is False


def test_the_main_content_is_marked_only_where_nothing_can_change() -> None:
    wrapped = "<body><div id=page><p>All of it.</p></div></body>"
    ir = parse_html(wrapped, "w.html", set())
    assert '<div id=page role="main">' in write_html(wrapped, ir, "", "").text
    loose = "<body><h1>A</h1><p>B</p></body>"
    ir = parse_html(loose, "l.html", set())
    written = write_html(loose, ir, "", "").text
    assert written == "<body><main><h1>A</h1><p>B</p></main></body>"
    assert verify_html(loose, written, [], wrapped=True) == []
    # A rule for the body's children would stop matching inside <main>
    styled = "<style>body > p { color: red }</style><body><h1>A</h1><p>B</p></body>"
    assert "main_wrap" not in parse_html(styled, "s.html", set()).metadata


def test_a_page_in_another_encoding_is_written_back_in_it() -> None:
    data = '<meta charset="windows-1252"><p>Café</p><img src="x.png">'.encode("cp1252")
    decoded = decode_page(data)
    assert decoded is not None and decoded.encoding == "cp1252"
    assert encode_page("Café → ok", decoded.encoding) == "Café &#8594; ok".encode("cp1252")


def test_pages_and_what_comes_with_software_are_told_apart(tmp_path: Path) -> None:
    (tmp_path / "week1.html").write_text("<p>Notes</p>", encoding="utf-8")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "readme.html").write_text("<p>x</p>", encoding="utf-8")
    (tmp_path / "README.md").write_text("# About\n", encoding="utf-8")
    assert list_main_files(tmp_path) == ["week1.html"]
    assert adapter_name_for("week1.HTM") == "html"


def test_a_page_built_by_its_scripts_is_stopped_before_it_runs(tmp_path: Path) -> None:
    (tmp_path / "app.html").write_text(
        '<body><div id="root"></div><script src="app.js"></script></body>', encoding="utf-8"
    )
    result = HtmlAdapter().preflight(Bundle.from_path(tmp_path, "app.html"))
    assert not result.ok
    assert result.issues[0].code == "page_built_by_scripts"


def test_a_page_run_returns_the_fixed_page(tmp_path: Path) -> None:
    source = tmp_path / "in"
    source.mkdir()
    (source / "course.html").write_text(PAGE, encoding="utf-8", newline="")
    client = FakeModelClient({}, default_generator=_good_fake_response)
    done = run_to_folder(
        source, client, Settings(model_provider="fake"), effort="low", output_root=tmp_path / "out"
    )
    manifest = json.loads((done.folder.root / "manifest.json").read_text())
    assert [o["path"] for o in manifest["outputs"]] == [
        "output/updated.html",
        "output/changes.txt",
    ]
    page = (done.folder.output_dir / "updated.html").read_text(encoding="utf-8")
    assert '<HTML lang="en' in page and "<title>" in page
    assert done.state.final_ir.source_format == "html"
    assert done.stats.fidelity.value == 100.0
    # The upload itself is left as it was
    assert (source / "course.html").read_bytes().decode("utf-8") == PAGE


def test_an_xhtml_page_that_names_its_encoding_is_read() -> None:
    source = (
        '<?xml version="1.0" encoding="UTF-8"?>\n<html xmlns="http://www.w3.org/1999/xhtml">'
        "<head><title>Hours</title></head><body><h1>Hours</h1>"
        "<p>Monday<br />Friday</p></body></html>"
    )
    ir = parse_html(source, "x.html", set())
    written = write_html(source, ir, "", "en")
    assert verify_html(source, written.text, [], wrapped=True) == []
    assert check_html(written.text)["language"]


def test_a_bold_first_row_becomes_header_cells_that_look_the_same() -> None:
    source = "<table><tr><td><b>Week</b><td><b>Topic</b><tr><td>1<td>Intro</table>"
    ir = parse_html(source, "t.html", set())
    assert "table_without_headers" not in [issue.code for issue in ir.issues]
    written = write_html(source, ir, "", "").text
    assert (
        '<th style="font-weight: inherit; text-align: inherit" scope="col"><b>Week</b>' in written
    )
    assert verify_html(source, written, [], wrapped=True) == []
    # Styles that name table cells would stop reaching a header cell, so the row stays
    styled = "<style>td { padding: 4px }</style>" + source
    assert "promote_header_row" not in [
        key for e in parse_html(styled, "s.html", set()).elements.values() for key in e.attrs
    ]


def test_frames_and_search_boxes_are_named_from_what_they_are() -> None:
    source = (
        "<h2>Lecture video</h2><iframe src='https://www.youtube.com/embed/x'></iframe>"
        "<form><input type=search name=q><button>Go</button></form>"
    )
    ir = parse_html(source, "f.html", set())
    written = write_html(source, ir, "", "").text
    assert 'title="YouTube video: Lecture video"' in written
    assert 'aria-label="Search"' in written
    assert verify_html(source, written, [], wrapped=True) == []


def test_moving_text_stands_still_and_sub_lists_join_their_item() -> None:
    source = (
        "<body><marquee>News</marquee><ul><li>a</li>\n<ul><li>a1</li></ul><li>b</li></ul></body>"
    )
    ir = parse_html(source, "m.html", set())
    written = write_html(source, ir, "", "").text
    assert "<div>News</div>" in written
    assert "<ul><li>a\n<ul><li>a1</li></ul></li><li>b</li></ul>" in written
    planned = [*json.loads(ir.metadata["colour_fixes"]), *json.loads(ir.metadata["reshaped"])]
    assert verify_html(source, written, planned, wrapped=True) == []
    assert "list_contains_other" not in [issue.code for issue in ir.issues]


def test_a_list_that_only_indents_another_is_no_list_of_its_own() -> None:
    source = "<ul>\n<ul><li>a</li><li>b</li></ul>\n</ul>"
    written = write_html(source, parse_html(source, "l.html", set()), "", "").text
    assert '<ul role="presentation">' in written


def test_a_figure_in_a_document_is_described_as_part_of_a_document() -> None:
    from a11y_pipeline.capabilities.base import FigureDescriptionInput, FigureJudgeInput
    from a11y_pipeline.capabilities.figure_description import FigureDescriptionCapability
    from a11y_pipeline.capabilities.figure_judge import FigureJudgeCapability
    from a11y_pipeline.capabilities.quote_check import QuoteCheckCapability

    figure = FigureDescriptionInput(
        element_id="slide_01/figure_01",
        subtype="image",
        image_png=b"x",
        source_code=None,
        visible_labels=[],
        slide_title="Grading",
        nearby_text=[],
        other_titles=["Schedule"],
    )
    client = FakeModelClient({})
    slide = FigureDescriptionCapability(client).build_request(figure)
    document = FigureDescriptionCapability(client).build_request(
        figure.model_copy(update={"material": "document"})
    )
    # A slide deck's request is exactly what it was; a document's speaks of its sections
    assert slide.prompt_version == "figure_description_v6"
    assert '"slide_title": "Grading"' in slide.messages[0].text
    assert document.prompt_version == "figure_description_v7"
    assert '"section_title": "Grading"' in document.messages[0].text
    assert "course document" in document.system and "lecture slide" not in document.system
    judge = FigureJudgeCapability(client).build_request(
        FigureJudgeInput(element_id="a", image_png=b"x", alt_text="A chart.", material="document")
    )
    assert judge.prompt_version == "figure_judge_v2"
    quote = QuoteCheckCapability(client).build_request("a", b"x", ["Week"], "document")
    assert quote.prompt_version == "quote_check_v2"


def test_a_page_run_describes_its_pictures_as_parts_of_a_document(tmp_path: Path) -> None:
    source = tmp_path / "in"
    source.mkdir()
    (source / "course.html").write_text(PAGE, encoding="utf-8")
    client = FakeModelClient({}, default_generator=_good_fake_response)
    done = run_to_folder(
        source, client, Settings(model_provider="fake"), effort="low", output_root=tmp_path / "out"
    )
    assert {i.material for i in done.state.figure_inputs.values()} == {"document"}
