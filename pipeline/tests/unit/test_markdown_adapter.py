import json
from pathlib import Path

from PIL import Image

from a11y_pipeline.adapters import adapter_name_for
from a11y_pipeline.adapters.markdown.html import render_page
from a11y_pipeline.adapters.markdown.parser import parse_markdown
from a11y_pipeline.adapters.markdown.writer import verify_markdown, write_markdown
from a11y_pipeline.bundle.mainfile import list_main_files
from a11y_pipeline.cli import _good_fake_response
from a11y_pipeline.config import Settings
from a11y_pipeline.evaluation.html_checks import check_html
from a11y_pipeline.models.fake import FakeModelClient
from a11y_pipeline.runs.folder import run_to_folder

NOTES = """---
title: Search Methods
---

# Search Methods

Breadth first search explores the tree one level at a time.

### Costs

- Time grows with the branching factor
  - and with the depth
- Memory too

![](figs/tree.png)

<img src="figs/queue.png">

![Queue of nodes waiting to be expanded](figs/queue.png)

$$
f(n) = g(n) + h(n)
$$

The cost is $$c = b^d$$ for depth $d$.

| Method | Complete |
|---|---|
| BFS | yes |

Read more [here](https://example.edu) or see [](https://example.edu/blank).

**Summary**

Both searches find a goal.
"""


def _elements(document):
    return [document.elements[e] for c in document.containers for e in c.element_ids]


def test_markdown_is_read_into_headings_lists_figures_maths_and_tables() -> None:
    document = parse_markdown(NOTES, "notes.md", {"figs/tree.png", "figs/queue.png"})
    elements = _elements(document)
    headings = [
        (e.attrs["level"], e.content["text"]) for e in elements if e.semantic_type == "heading"
    ]
    assert headings == [(1, "Search Methods"), (3, "Costs")]
    items = [
        (e.attrs["level"], e.content["text"]) for e in elements if e.semantic_type == "list_item"
    ]
    assert items == [
        (1, "Time grows with the branching factor"),
        (2, "and with the depth"),
        (1, "Memory too"),
    ]
    figures = [e for e in elements if e.semantic_type == "figure"]
    assert [(f.attrs["syntax"], f.accessibility.status) for f in figures] == [
        ("markdown", "needs_description"),
        ("html", "needs_description"),
        ("markdown", "done"),
    ]
    # The author's own description is kept as theirs
    assert figures[2].accessibility.locked
    maths = [e.content["tex"] for e in elements if e.semantic_type == "formula"]
    assert maths == ["f(n) = g(n) + h(n)", "c = b^d"]
    assert all(e.accessibility.role == "MathML" for e in elements if e.semantic_type == "formula")
    (table,) = [e for e in elements if e.semantic_type == "table"]
    assert table.attrs["rows"] == [["Method", "Complete"], ["BFS", "yes"]]
    assert document.metadata["title"] == "Search Methods"
    codes = sorted(issue.code for issue in document.issues)
    assert codes == ["link_without_text", "vague_link_text"]
    # The bold line on its own is offered to the outline step as a heading
    outline = next(e for e in elements if e.subtype == "document_outline")
    summary = next(e for e in elements if e.content.get("text") == "Summary")
    assert outline.attrs["candidates"] == [summary.id]


def test_maths_lines_that_look_like_markdown_stay_maths() -> None:
    # "=" under a line is a heading underline, and "$$" at a line's start opens a block,
    # except inside maths
    source = "Then $$y\n=\nx$$ holds.\n\n$$a=b$$ where $a$ is known.\n\n## Next\n"
    elements = _elements(parse_markdown(source, "n.md", set()))
    assert [e.semantic_type for e in elements if e.subtype != "document_outline"] == [
        "paragraph",
        "formula",
        "paragraph",
        "formula",
        "heading",
    ]


def test_fixes_are_written_into_their_own_lines_and_proved() -> None:
    document = parse_markdown(NOTES, "notes.md", {"figs/tree.png", "figs/queue.png"})
    figures = [e for e in _elements(document) if e.semantic_type == "figure"]
    for figure, alt in zip(figures[:2], ["A [tree] of nodes", 'Nodes "in" a queue'], strict=True):
        figure.accessibility.alt_text = alt
        figure.accessibility.status = "model_generated"
    summary = next(e for e in _elements(document) if e.content.get("text") == "Summary")
    summary.attrs["outline_level"] = 2
    written = write_markdown(NOTES, document)
    assert "![A \\[tree\\] of nodes](figs/tree.png)" in written.text
    assert '<img alt="Nodes &quot;in&quot; a queue" src="figs/queue.png">' in written.text
    # The heading that skipped a level now follows the one before it
    assert "\n## Costs\n" in written.text and "### Costs" not in written.text
    assert "\n## Summary\n" in written.text
    # The author's description and everything else are untouched
    assert "![Queue of nodes waiting to be expanded](figs/queue.png)" in written.text
    assert written.text.count("\n") == NOTES.count("\n")
    assert verify_markdown(NOTES, written.text, document, "notes.md") == []
    # A write that changed the words is caught
    broken = written.text.replace("one level at a time", "one level")
    assert [i.code for i in verify_markdown(NOTES, broken, document, "notes.md")] == [
        "content_changed"
    ]


def test_the_web_page_has_what_a_screen_reader_needs(tmp_path: Path) -> None:
    (tmp_path / "figs").mkdir()
    Image.new("RGB", (4, 4), "red").save(tmp_path / "figs" / "tree.png")
    source = (
        "## Costs\n\n![A tree](figs/tree.png)\n\n$$\nx^2\n$$\n\n| A | B |\n|---|---|\n| 1 | 2 |\n"
    )
    page = render_page(source, tmp_path, "Search Methods", "en-US", {"x^2": "x squared"})
    assert '<html lang="en-US">' in page and "<title>Search Methods</title>" in page
    # One top-level heading, added from the title when the notes have none
    assert "<h1>Search Methods</h1>" in page and "<main>" in page
    assert 'src="data:image/png;base64,' in page
    assert 'aria-label="x squared"' in page and 'alttext="x^2"' in page
    assert '<th scope="col">A</th>' in page
    assert all(check_html(page).values())


def test_markdown_is_the_material_only_when_nothing_else_is(tmp_path: Path) -> None:
    (tmp_path / "week1.md").write_text("# Week 1\n", encoding="utf-8")
    assert list_main_files(tmp_path) == ["week1.md"]
    assert adapter_name_for("week1.md") == "markdown"
    assert adapter_name_for("lab.qmd") == "markdown"
    # Beside a Beamer project, a README describes it
    (tmp_path / "slides.tex").write_text(
        "\\documentclass{beamer}\n\\begin{document}\n\\end{document}\n", encoding="utf-8"
    )
    assert list_main_files(tmp_path) == ["slides.tex"]


def test_a_markdown_run_returns_fixed_notes_and_an_accessible_page(tmp_path: Path) -> None:
    source = tmp_path / "in"
    (source / "figs").mkdir(parents=True)
    Image.new("RGB", (40, 30), "blue").save(source / "figs" / "tree.png")
    (source / "notes.md").write_text(
        "# Search\n\nBreadth first search explores level by level.\n\n![](figs/tree.png)\n",
        encoding="utf-8",
    )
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
    updated = (done.folder.output_dir / "updated.md").read_text(encoding="utf-8")
    assert "![](figs/tree.png)" not in updated
    page = (done.folder.output_dir / "updated.html").read_text(encoding="utf-8")
    assert all(check_html(page).values())
    assert done.stats.fidelity.value == 100.0
    assert done.stats.accessibility.applicable_metrics["C"] == 100.0


def test_a_picture_on_the_web_without_a_description_is_reported() -> None:
    source = "# Tool\n\n[![](https://img.example.com/build.svg)](https://ci.example.com)\n"
    document = parse_markdown(source, "README.md", set())
    (figure,) = [e for e in _elements(document) if e.semantic_type == "figure"]
    assert figure.accessibility.status == "missing_asset" and figure.attrs["remote"]
    # The link round it then has no words either
    assert sorted(issue.code for issue in document.issues) == [
        "link_without_text",
        "remote_image_not_described",
    ]
