import json
from pathlib import Path

import pikepdf
from pdf_pages import make_pdf, picture, text

from a11y_pipeline.adapters import get_adapter
from a11y_pipeline.analysis.needs import analyze_needs
from a11y_pipeline.bundle.bundle import Bundle
from a11y_pipeline.capabilities.base import FigureDescriptionInput
from a11y_pipeline.capabilities.formula_description import (
    FormulaDescriptionCapability,
    reading_matches,
)
from a11y_pipeline.cli import _good_fake_response
from a11y_pipeline.config import Settings
from a11y_pipeline.models.fake import FakeModelClient
from a11y_pipeline.runs.folder import run_to_folder

SLIDE = (720, 540)
# A titled slide with a sentence, a displayed equation and a picture
STEP = (
    text(40, 470, "Logistic Regression", size=20)
    + text(40, 420, "The model predicts")
    + text(300, 360, "y=wx+b", font="F2")
    + picture(200, 60, 300, 200)
)


def _input(drawn: str, element_id: str = "slide_01/formula_01") -> FigureDescriptionInput:
    return FigureDescriptionInput(
        element_id=element_id,
        subtype="formula",
        image_png=b"png",
        source_code=None,
        visible_labels=[],
        slide_title="Logistic Regression",
        nearby_text=["The model predicts"],
        rendered_text=[drawn],
    )


def test_a_reading_must_hold_the_symbols_the_pdf_stores() -> None:
    # Stored text has the symbols out of order and misses lines such as fraction bars
    drawn = "P(y = 1 | x) = 1 + exp (−(b + w ⊤ x)) 1"
    assert reading_matches(
        r"\mathbb{P}(y = 1 \mid x) = \frac{1}{1 + \exp(-(b + w^{\top} x))}", drawn
    )
    # Words LaTeX draws from a command count as written
    assert reading_matches(
        r"\arg\max_{w,b} \sum_i \log P(y_i|x_i;w,b)", "arg w,b max i log P(y i | x i ; w, b)"
    )
    # Greek letters match by name, accents are dropped, and TeX's maps-to arrow is not a 7
    assert reading_matches(
        r"x \mid y \sim \mathcal{N}(\mu_c, \sigma_c^2)", "c , σ c 2 ) x | y ∼ N (µ"
    )
    assert reading_matches(r"\hat{f} : x \mapsto \hat{y}", "f ˆ : x 7→ ŷ.")
    # An invented or a different expression is not
    assert not reading_matches(r"\alpha + \beta = 7", "w x y z q")
    assert not reading_matches(r"y = mx + c + d + e + f", "y = w x")
    # Too little stored text to check against
    assert reading_matches(r"\sigma", "σ")


def test_a_formula_is_read_aloud_as_latex_and_words() -> None:
    client = FakeModelClient(
        {"slide_01/formula_01": [{"latex": "y = w x + b", "spoken": "y equals w x plus b"}]}
    )
    result = FormulaDescriptionCapability(client).run(_input("y=wx+b"), run_id="r")
    values = {patch.path: patch.value for patch in result.patches}
    assert values == {
        "accessibility.alt_text": "y equals w x plus b",
        "attrs.latex": "y = w x + b",
        "accessibility.status": "model_generated",
    }
    assert result.history is not None


def test_a_reading_that_does_not_match_is_retried_then_not_used() -> None:
    wrong = {"latex": r"\alpha = \beta + \gamma", "spoken": "alpha equals beta plus gamma"}
    client = FakeModelClient({"slide_01/formula_01": [wrong, wrong]})
    result = FormulaDescriptionCapability(client).run(_input("y=wx+b"), run_id="r")
    assert [(p.path, p.value) for p in result.patches] == [("accessibility.status", "failed")]
    # The retry was told what was wrong
    assert "do not match" in client.requests[1].messages[0].text
    right = {"latex": "y = wx + b", "spoken": "y equals w x plus b"}
    client = FakeModelClient({"slide_01/formula_01": [wrong, right]})
    result = FormulaDescriptionCapability(client).run(_input("y=wx+b"), run_id="r")
    assert result.patches[0].value == "y equals w x plus b"


def test_formulas_are_read_after_figures_are_described(tmp_path: Path) -> None:
    make_pdf(tmp_path / "deck.pdf", [STEP], size=SLIDE)
    adapter = get_adapter("pdf")
    bundle = Bundle.from_path(tmp_path)
    document = adapter.build_ir(bundle, adapter.preflight(bundle))
    tasks = analyze_needs(document)
    assert [(t.element_id, t.capability) for t in tasks] == [
        ("slide_01/figure_01", "figure_description"),
        ("slide_01/formula_01", "formula_description"),
    ]


def test_a_pdf_run_reads_each_formula_once_and_tags_it_with_its_reading(tmp_path: Path) -> None:
    source = tmp_path / "in"
    source.mkdir()
    # A later slide, with its own title, shows the same formula again
    recap = text(40, 470, "Summary", size=20) + text(300, 360, "y=wx+b", font="F2")
    make_pdf(source / "deck.pdf", [STEP, recap], size=SLIDE)
    client = FakeModelClient({}, default_generator=_good_fake_response)
    done = run_to_folder(
        source, client, Settings(model_provider="fake"), effort="low", output_root=tmp_path / "out"
    )
    formula_requests = [r for r in client.requests if r.prompt_version.startswith("formula")]
    # The same formula drawn the same way is read once
    assert [r.element_id for r in formula_requests] == ["slide_01/formula_01"]
    formulas = [e for e in done.state.final_ir.elements.values() if e.semantic_type == "formula"]
    assert [(e.accessibility.status, e.accessibility.alt_text) for e in formulas] == [
        ("model_generated", "y=wx+b"),
        ("model_generated", "y=wx+b"),
    ]
    with pikepdf.open(done.folder.output_dir / "updated.pdf") as pdf:
        nodes = pdf.Root.StructTreeRoot.K[0].K
        formula = next(node for node in nodes if str(node.S) == "/Formula")
        assert str(formula.Alt) == "y=wx+b"
    manifest = json.loads((done.folder.root / "manifest.json").read_text())
    assert manifest["outputs"][0]["path"] == "output/updated.pdf"
    assert done.stats.accessibility.applicable_metrics["M"] == 100.0


def test_a_formula_left_unread_is_tagged_with_its_stored_text_and_flagged(tmp_path: Path) -> None:
    from a11y_pipeline.adapters.pdf.tagging import tag_document

    make_pdf(tmp_path / "deck.pdf", [STEP], size=SLIDE)
    adapter = get_adapter("pdf")
    bundle = Bundle.from_path(tmp_path)
    document = adapter.build_ir(bundle, adapter.preflight(bundle))
    result = tag_document(tmp_path / "deck.pdf", document, tmp_path / "out" / "deck.pdf")
    assert [issue.code for issue in result.issues if "formula" in issue.code] == [
        "formula_read_as_stored"
    ]
    with pikepdf.open(tmp_path / "out" / "deck.pdf") as pdf:
        nodes = pdf.Root.StructTreeRoot.K[0].K
        assert str(next(node for node in nodes if str(node.S) == "/Formula").Alt) == "y=wx+b"
