import json
from pathlib import Path

from PIL import Image

from a11y_pipeline.adapters import adapter_name_for
from a11y_pipeline.adapters.markdown.html import render_page
from a11y_pipeline.adapters.markdown.parser import parse_markdown
from a11y_pipeline.adapters.markdown.writer import verify_markdown, write_markdown
from a11y_pipeline.bundle.mainfile import is_notes_path, list_main_files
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


VAULT_NOTE = """# Week 3

Some ==key== words, as [[Week 2|last week]] showed. %%remember to add the proof%%

![[Pasted image 20261120143000.png]]

![[queue.png|400]]

![[stack.png|Stack of three plates|300]]

![[Week 2]]

> [!tip] Remember
> A queue is first in, first out.

![|250](attachments/Pasted%20image%202.png)

![][tree] and ![tree]

[tree]: <attachments/tree diagram.png>

Breadth first search ^bfs-def
"""
VAULT_FILES = {
    "attachments/Pasted image 20261120143000.png",
    "attachments/queue.png",
    "stack.png",
    "attachments/Pasted image 2.png",
    "attachments/tree diagram.png",
}


def test_obsidian_notes_are_read_as_obsidian_shows_them() -> None:
    document = parse_markdown(VAULT_NOTE, "notes/week3.md", VAULT_FILES)
    elements = _elements(document)
    figures = [e for e in elements if e.semantic_type == "figure"]
    # Pictures are found by their name anywhere in the vault, with their width
    assert [(f.attrs["asset"], f.attrs["width"], f.accessibility.status) for f in figures] == [
        ("attachments/Pasted image 20261120143000.png", None, "needs_description"),
        ("attachments/queue.png", 400, "needs_description"),
        ("stack.png", 300, "done"),
        ("attachments/Pasted image 2.png", None, "needs_description"),
        ("attachments/tree diagram.png", None, "needs_description"),
        ("attachments/tree diagram.png", None, "done"),
    ]
    texts = [e.content.get("text") for e in elements if e.semantic_type == "paragraph"]
    # Links read as their names; comments, block ids and callout markers are never shown
    assert "Some key words, as last week showed." in texts
    assert "Remember A queue is first in, first out." in texts
    assert "Breadth first search" in texts
    assert [i.code for i in document.issues] == ["embedded_file_not_shown"]


def test_obsidian_pictures_get_their_descriptions_in_markdown_every_reader_shows() -> None:
    document = parse_markdown(VAULT_NOTE, "notes/week3.md", VAULT_FILES)
    for figure in _elements(document):
        if figure.semantic_type == "figure" and not figure.accessibility.locked:
            figure.accessibility.alt_text = "A diagram"
            figure.accessibility.status = "model_generated"
    written = write_markdown(VAULT_NOTE, document)
    assert written.issues == []
    assert "![A diagram](../attachments/Pasted%20image%2020261120143000.png)" in written.text
    # The width is kept, and the author's own description stays as written
    assert "![A diagram|400](../attachments/queue.png)" in written.text
    assert "![[stack.png|Stack of three plates|300]]" in written.text
    # A path only Obsidian follows becomes one every reader follows
    assert "![A diagram|250](../attachments/Pasted%20image%202.png)" in written.text
    # A reference named by its alt text keeps its name
    assert "![A diagram][tree] and ![tree]" in written.text
    assert verify_markdown(VAULT_NOTE, written.text, document, "notes/week3.md") == []


def test_the_web_page_shows_obsidian_notes_as_obsidian_does(tmp_path: Path) -> None:
    (tmp_path / "notes").mkdir()
    (tmp_path / "attachments").mkdir()
    for name in VAULT_FILES:
        Image.new("RGB", (4, 4), "red").save(tmp_path / name)
    page = render_page(VAULT_NOTE, tmp_path / "notes", "Week 3", "en", {}, tmp_path)
    assert page.count('src="data:image/png;base64,') == 6
    assert 'alt="Stack of three plates" width="300"' in page
    assert "<mark>key</mark>" in page and "<strong>Remember</strong>" in page
    assert "remember to add the proof" not in page and "^bfs-def" not in page
    assert "[[" not in page and "[!tip]" not in page


def test_a_vaults_own_files_are_not_notes() -> None:
    assert is_notes_path("week3.md") and is_notes_path("course/lab.qmd")
    assert not is_notes_path(".trash/old.md")
    assert not is_notes_path(".obsidian/plugins/tool/README.md")
    assert not is_notes_path("Drawing 2026-11-20.excalidraw.md")


def test_markdown_that_is_not_from_obsidian_loses_nothing() -> None:
    # A "%%" in code or without a partner, numbers in double brackets and comparisons stay
    source = "| `%%` | percent |\n|---|---|\n| a | b |\n\nRate 50 %% of [[1, 2]] when x==y==z.\n"
    document = parse_markdown(source, "README.md", set())
    texts = [e.content.get("text") for e in _elements(document)]
    assert "Rate 50 %% of [[1, 2]] when x==y==z." in texts
    (table,) = [e for e in _elements(document) if e.semantic_type == "table"]
    assert table.attrs["rows"][0] == ["%%", "percent"]
