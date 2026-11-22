import re
from pathlib import Path

import pikepdf
from pdf_pages import make_pdf, text
from pikepdf import Array, Dictionary, Name

from a11y_pipeline.adapters import get_adapter
from a11y_pipeline.adapters.pdf.fonts import add_unicode_maps, glyph_text
from a11y_pipeline.adapters.pdf.tagging import tag_document
from a11y_pipeline.bundle.bundle import Bundle
from a11y_pipeline.render.pixeldiff import compare_pdf_pixels


def _font(pdf: pikepdf.Pdf, **entries) -> Dictionary:
    return pdf.make_indirect(Dictionary(Type=Name.Font, **entries))


def _program(pdf: pikepdf.Pdf, encoding: str) -> pikepdf.Stream:
    # A Type 1 font program's clear-text part, which holds its own encoding
    clear = "%!PS-AdobeFont-1.0: CMEX10\n/Encoding 256 array\n"
    clear += f"{encoding}readonly def\ncurrentfile eexec\n"
    data = clear.encode("latin-1") + b"\x00" * 16
    return pdf.make_stream(data, Length1=len(clear), Length2=16, Length3=0)


def _map(font: Dictionary) -> dict[int, str]:
    cmap = font.ToUnicode.read_bytes().decode("ascii").split("endcodespacerange")[1]
    return {
        int(code, 16): bytes.fromhex(value).decode("utf-16-be")
        for code, value in re.findall(r"<([0-9A-F]{2})> <([0-9A-F]+)>", cmap)
    }


def test_glyph_names_read_as_text() -> None:
    assert glyph_text("alpha") == "α"
    assert glyph_text("element") == "∈"
    # TeX's sized delimiters and operators read as the plain glyph
    assert glyph_text("summationdisplay") == "∑"
    assert glyph_text("parenleftBigg") == "("
    assert glyph_text("mapsto") == "↦"
    assert glyph_text("uni2192") == "→"
    assert glyph_text("eight.taboldstyle") == "8"
    assert glyph_text("g123") is None


def test_a_tex_font_without_a_map_is_given_one_from_its_glyph_names() -> None:
    pdf = pikepdf.new()
    program = _program(pdf, "dup 32 /parenleftBigg put\ndup 88 /summationdisplay put\n")
    font = _font(
        pdf,
        Subtype=Name.Type1,
        BaseFont=Name("/ABCDEF+CMEX10"),
        FirstChar=0,
        LastChar=127,
        FontDescriptor=Dictionary(Type=Name.FontDescriptor, Flags=4, FontFile=program),
    )
    assert add_unicode_maps(pdf) == ["ABCDEF+CMEX10"]
    assert _map(font) == {32: "(", 88: "∑"}


def test_a_map_the_font_has_is_kept_and_only_completed() -> None:
    pdf = pikepdf.new()
    program = _program(pdf, "dup 40 /braceleftBigg put\ndup 48 /parenlefttp put\n")
    existing = pdf.make_stream(
        b"begincmap\n1 begincodespacerange\n<00> <FF>\nendcodespacerange\n"
        b"1 beginbfchar\n<30> <F8EB>\nendbfchar\n1 beginbfrange\n<41> <42> <0058>\nendbfrange\n"
        b"endcmap\n"
    )
    font = _font(
        pdf,
        Subtype=Name.Type1,
        BaseFont=Name.CMEX10,
        FontDescriptor=Dictionary(Type=Name.FontDescriptor, Flags=4, FontFile=program),
        ToUnicode=existing,
    )
    add_unicode_maps(pdf)
    # The font's own choices stay as they were, including its ranges
    assert _map(font) == {40: "{", 48: "", 65: "X", 66: "Y"}


def test_differences_over_a_named_encoding_are_read_with_it() -> None:
    pdf = pikepdf.new()
    font = _font(
        pdf,
        Subtype=Name.Type1,
        BaseFont=Name.Helvetica,
        FirstChar=65,
        LastChar=67,
        Encoding=Dictionary(
            BaseEncoding=Name.WinAnsiEncoding, Differences=Array([66, Name.bullet])
        ),
    )
    add_unicode_maps(pdf)
    assert _map(font) == {65: "A", 66: "•", 67: "C"}


def test_glyph_labels_that_name_no_character_are_not_mapped() -> None:
    pdf = pikepdf.new()
    font = _font(
        pdf,
        Subtype=Name.Type3,
        FirstChar=1,
        LastChar=3,
        Encoding=Dictionary(Differences=Array([1, Name.a1, Name.g7, Name.x])),
    )
    add_unicode_maps(pdf)
    assert _map(font) == {3: "x"}


def test_a_symbol_font_whose_encoding_is_unknown_is_left_alone() -> None:
    pdf = pikepdf.new()
    _font(pdf, Subtype=Name.Type1, BaseFont=Name.Symbol)
    _font(pdf, Subtype=Name.Type0, BaseFont=Name("/Arial"), Encoding=Name("/Identity-H"))
    assert add_unicode_maps(pdf) == []


def test_tagging_maps_fonts_without_changing_how_pages_look(tmp_path: Path) -> None:
    source = make_pdf(tmp_path / "page.pdf", [text(72, 700, "Plain words")])
    adapter = get_adapter("pdf")
    bundle = Bundle.from_path(tmp_path)
    document = adapter.build_ir(bundle, adapter.preflight(bundle))
    result = tag_document(source, document, tmp_path / "out" / "page.pdf")
    assert any(op.operation == "map_font_text" for op in result.operations)
    with pikepdf.open(tmp_path / "out" / "page.pdf") as pdf:
        font = pdf.pages[0].Resources.Font.F1
        assert _map(font)[ord("P")] == "P"
    assert compare_pdf_pixels(source, tmp_path / "out" / "page.pdf").identical
