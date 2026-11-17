from pathlib import Path

import pikepdf
import pytest
from pdf_pages import box, make_pdf, picture, text

from a11y_pipeline.adapters.pdf.content import read_page


def _pieces(tmp_path: Path, content: str, form: str | None = None):
    path = make_pdf(tmp_path / "page.pdf", [content], form)
    with pikepdf.open(path) as pdf:
        return read_page(pdf.pages[0]).pieces


def test_a_line_of_text_is_found_where_it_is_drawn(tmp_path: Path) -> None:
    (piece,) = _pieces(tmp_path, text(72, 700, "Hello"))
    assert piece.kind == "text"
    assert piece.glyphs == 5
    assert piece.font_size == 12
    # Five glyphs half a font size wide, from just below the baseline to near the cap height
    assert piece.bbox == pytest.approx((72, 700 - 0.22 * 12, 102, 700 + 0.78 * 12))


def test_scaling_and_kerning_move_the_text_as_a_viewer_draws_it(tmp_path: Path) -> None:
    content = "q 2 0 0 2 0 0 cm BT /F1 10 Tf 10 20 Td [(AB) -1000 (C)] TJ ET Q\n"
    (piece,) = _pieces(tmp_path, content)
    # Doubled, at 20 points; the gap of one em moves C a further 20 points to the right
    assert piece.font_size == 20
    assert piece.bbox[0] == pytest.approx(20)
    assert piece.bbox[2] == pytest.approx(20 + 3 * 10 + 20)


def test_each_text_instruction_is_its_own_piece(tmp_path: Path) -> None:
    content = "BT /F1 12 Tf 72 700 Td (Title) Tj 0 -40 Td (Body text) Tj ET\n"
    title, body = _pieces(tmp_path, content)
    assert (title.start, body.start) == (3, 5)
    assert title.in_text_object and body.in_text_object
    assert body.bbox[1] < title.bbox[1]


def test_pictures_paths_and_hidden_clips_are_told_apart(tmp_path: Path) -> None:
    content = (
        picture(10, 20, 100, 50)
        + box(300, 300, 40, 10)
        + "0 0 612 792 re W n\n"  # a clip draws nothing
        + "BT 3 Tr /F1 12 Tf 72 72 Td (scan) Tj ET\n"
    )
    image, path, invisible = _pieces(tmp_path, content)
    assert (image.kind, image.bbox) == ("image", (10, 20, 110, 70))
    assert (path.kind, path.bbox) == ("path", (300, 300, 340, 310))
    assert invisible.invisible


def test_a_form_is_one_piece_holding_what_it_draws(tmp_path: Path) -> None:
    content = "q 1 0 0 1 100 500 cm /Fm1 Do Q\n"
    (form,) = _pieces(tmp_path, content, form=text(0, 10, "In a form"))
    assert form.kind == "form"
    assert form.form_has_text
    assert form.bbox[0] == pytest.approx(100)
    assert form.bbox[1] == pytest.approx(510 - 0.22 * 12)


def test_marked_content_says_which_tag_a_piece_belongs_to(tmp_path: Path) -> None:
    content = (
        "/P <</MCID 4>> BDC "
        + text(72, 700, "Tagged")
        + "EMC /Artifact BMC "
        + box(0, 0, 10, 10)
        + "EMC\n"
    )
    tagged, artifact = _pieces(tmp_path, content)
    assert (tagged.tag, tagged.mcid) == ("/P", 4)
    assert (artifact.tag, artifact.mcid) == ("/Artifact", None)
