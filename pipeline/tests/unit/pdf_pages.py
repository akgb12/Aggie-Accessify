from pathlib import Path

import pikepdf

# Small PDFs built from hand-written content streams, so tests know exactly what each page
# draws. The font is Helvetica without widths, so every glyph is half the font size wide.

WIDTH, HEIGHT = 612, 792


def make_pdf(
    path: Path,
    pages: list[str],
    form: str | None = None,
    size: tuple[int, int] = (WIDTH, HEIGHT),
) -> Path:
    # One page per content stream; every page can draw /Im1 (a picture) and /Fm1 (a form
    # drawing `form`, 200 by 40 points), and write in /F1 (Helvetica) or /F2 (a math font)
    pdf = pikepdf.new()
    font = pdf.make_indirect(
        pikepdf.Dictionary(
            Type=pikepdf.Name.Font, Subtype=pikepdf.Name.Type1, BaseFont=pikepdf.Name.Helvetica
        )
    )
    # A math font by name, as TeX's math italic is called
    math = pdf.make_indirect(
        pikepdf.Dictionary(
            Type=pikepdf.Name.Font, Subtype=pikepdf.Name.Type1, BaseFont=pikepdf.Name("/CMMI10")
        )
    )
    image = pdf.make_stream(
        bytes([255, 0, 0] * 4),
        Type=pikepdf.Name.XObject,
        Subtype=pikepdf.Name.Image,
        Width=2,
        Height=2,
        ColorSpace=pikepdf.Name.DeviceRGB,
        BitsPerComponent=8,
    )
    xobjects = pikepdf.Dictionary(Im1=image)
    if form is not None:
        xobjects.Fm1 = pdf.make_stream(
            form.encode("latin-1"),
            Type=pikepdf.Name.XObject,
            Subtype=pikepdf.Name.Form,
            BBox=pikepdf.Array([0, 0, 200, 40]),
            Resources=pikepdf.Dictionary(Font=pikepdf.Dictionary(F1=font)),
        )
    for content in pages:
        page = pikepdf.Dictionary(
            Type=pikepdf.Name.Page,
            MediaBox=pikepdf.Array([0, 0, *size]),
            Resources=pikepdf.Dictionary(
                Font=pikepdf.Dictionary(F1=font, F2=math), XObject=xobjects
            ),
            Contents=pdf.make_stream(content.encode("latin-1")),
        )
        pdf.pages.append(pikepdf.Page(page))
    pdf.save(path)
    return path


def text(x: float, y: float, words: str, size: float = 12, font: str = "F1") -> str:
    # One line of text with its baseline starting at (x, y)
    return f"BT /{font} {size} Tf {x} {y} Td ({words}) Tj ET\n"


def picture(x: float, y: float, width: float, height: float) -> str:
    return f"q {width} 0 0 {height} {x} {y} cm /Im1 Do Q\n"


def box(x: float, y: float, width: float, height: float) -> str:
    return f"{x} {y} {width} {height} re f\n"
