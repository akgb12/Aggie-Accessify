import json
from pathlib import Path

import pikepdf
from pdf_pages import make_pdf, picture, text

from a11y_pipeline.cli import _good_fake_response
from a11y_pipeline.config import Settings
from a11y_pipeline.models.fake import FakeModelClient
from a11y_pipeline.runs.folder import run_to_folder

SLIDE = (720, 540)
# A title, a short line under it, a sentence, and two pictures side by side
PAGE = (
    text(40, 470, "Search Results", size=20)
    + text(40, 420, "Key idea", size=14)
    + text(40, 380, "Breadth first search explores the tree one level at a time")
    + picture(60, 60, 250, 200)
    + picture(420, 60, 250, 200)
)


def _run(tmp_path: Path, answers: list[dict] | None, effort: str = "high", pages=None):
    source = tmp_path / "in"
    source.mkdir(parents=True)
    make_pdf(source / "deck.pdf", pages or [PAGE], size=SLIDE)
    scripts = {"slide_01": answers} if answers else {}
    client = FakeModelClient(scripts, default_generator=_good_fake_response)
    done = run_to_folder(
        source, client, Settings(model_provider="fake"), effort=effort, output_root=tmp_path / "out"
    )
    manifest = json.loads((done.folder.root / "manifest.json").read_text())
    return done, manifest.get("layout_review"), client


def _roles(done) -> list[str]:
    with pikepdf.open(done.folder.output_dir / "updated.pdf") as pdf:
        return [str(node.S)[1:] for node in pdf.Root.StructTreeRoot.K[0].K]


def test_where_the_review_agrees_nothing_changes(tmp_path: Path) -> None:
    done, stats, _ = _run(tmp_path, None)
    assert stats["agreement"] == 100.0
    assert stats["outcomes"] == {"agreed": stats["decisions"]}
    assert _roles(done) == ["H1", "P", "P", "Figure", "Figure"]


def test_the_review_decides_meaning_and_every_decision_is_counted(tmp_path: Path) -> None:
    answer = {
        "blocks": [
            {"number": 1, "role": "title"},
            {"number": 2, "role": "heading"},
            {"number": 3, "role": "paragraph"},
            {"number": 4, "role": "decorative"},
            {"number": 5, "role": "figure"},
        ],
        "order": [1, 2, 3, 5, 4],
        "join_figures": [],
    }
    done, stats, _ = _run(tmp_path, [answer])
    # The short line becomes a heading one level down; the first picture is decoration
    assert _roles(done) == ["H1", "H2", "P", "Figure"]
    assert stats["decisions"] == 9
    assert stats["agreed"] == 6
    assert stats["by_kind"]["heading"] == {"decisions": 2, "agreed": 1, "agreement": 50.0}
    assert stats["by_kind"]["reading_order"]["agreed"] == 0
    assert stats["outcomes"]["model_applied"] == 3
    figures = [e for e in done.state.final_ir.elements.values() if e.semantic_type == "figure"]
    assert sorted(e.accessibility.decorative for e in figures) == [False, True]


def test_figures_the_review_joins_are_described_as_one(tmp_path: Path) -> None:
    answer = {
        "blocks": [
            {"number": 1, "role": "title"},
            {"number": 2, "role": "paragraph"},
            {"number": 3, "role": "paragraph"},
            {"number": 4, "role": "figure"},
            {"number": 5, "role": "figure"},
        ],
        "order": [1, 2, 3, 4, 5],
        "join_figures": [[4, 5]],
    }
    done, stats, client = _run(tmp_path, [answer])
    assert _roles(done) == ["H1", "P", "P", "Figure"]
    described = {r.element_id for r in client.requests if r.prompt_version.startswith("figure_d")}
    assert len(described) == 1
    assert stats["by_kind"]["figure_join"] == {"decisions": 1, "agreed": 0, "agreement": 0.0}


def test_what_cannot_be_applied_is_left_for_a_person(tmp_path: Path) -> None:
    answer = {
        "blocks": [
            {"number": 1, "role": "title"},
            {"number": 2, "role": "paragraph"},
            {"number": 3, "role": "table"},
            {"number": 4, "role": "figure"},
            {"number": 5, "role": "paragraph"},
        ],
        "order": [1, 2, 3, 4, 5],
        "join_figures": [],
    }
    done, stats, _ = _run(tmp_path, [answer])
    assert stats["outcomes"]["sent_to_review"] == 1
    # A picture stays a figure: that it is drawn as one is a fact read from the file
    assert stats["outcomes"]["code_kept"] == 1
    codes = [issue.code for issue in done.state.final_ir.issues]
    assert codes.count("layout_review_disagreement") == 1
    assert _roles(done) == ["H1", "P", "P", "Figure", "Figure"]


def test_effort_decides_which_pages_are_reviewed(tmp_path: Path) -> None:
    _, low, client = _run(tmp_path / "low", None, effort="low")
    assert low == {"pages_reviewed": 0, "decisions": 0}
    assert not [r for r in client.requests if r.prompt_version == "layout_review_v1"]
    # Medium reviews only pages the rules were unsure about: the first page's short line could
    # be a heading or not, while the second page is plain
    plain = text(40, 470, "Summary", size=20) + text(40, 400, "Both searches find a path")
    _, medium, _ = _run(tmp_path / "medium", None, effort="medium", pages=[PAGE, plain])
    assert medium["pages_reviewed"] == 1
    _, high, _ = _run(tmp_path / "high", None, effort="high", pages=[PAGE, plain])
    assert high["pages_reviewed"] == 2
