import hashlib
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

import pikepdf
from pikepdf import Dictionary, Name
from PIL import Image, ImageFilter

from a11y_pipeline.render.crop import page_box_points
from a11y_pipeline.render.ocr import OCR_TIMEOUT_SECONDS, find_tesseract
from a11y_pipeline.render.pages import render_page

# A scanned page is a picture of text, so a screen reader finds nothing on it. Tesseract reads
# the picture, and each word it reads is written over the word it came from as invisible text,
# the way OCR tools make a scan searchable. The page looks exactly as before; the words can now
# be read, tagged and checked like any other text.

OCR_DPI = 300
# Words Tesseract is less sure of than this are left out rather than read wrongly
MIN_CONFIDENCE = 45
# Courier: every glyph is 0.6 of the font size wide, so a word is stretched to its box exactly
GLYPH_WIDTH = 0.6
# The share of a line's box that a glyph of the font size fills, top of ascender to descender
LINE_SIZE = 0.85
# How far letters reach above and below the baseline, as shares of the font size, so a word's
# height gives its size whichever letters it has: a capital or a letter like "l" reaches the
# top, "i" and "j" nearly so, "a" only the x-height, and "g" drops below the baseline
TALL = set("ABCDEFGHIJKLMNOPQRSTUVWXYZbdfhklt0123456789()[]{}/|")
DOTTED = set("ij")
DESCENDING = set("gjpqy,;()[]{}|")
FONT_NAME = "/OCRText"
ANCHOR_NAME = "/OCRDrawing"
# The mark that tells the layout which pictures are drawings OCR found, not the scan itself
DRAWING_TAG = "/OCRDrawing"
# A bullet is a small solid mark just left of a line's first word: within this many line
# heights of it, this share to this share of the line's height across, and mostly filled
BULLET_REACH = 2.5
BULLET_SIZE = (0.15, 0.8)
BULLET_FILL = 0.35
SOLID_FILL = 0.6
# Pixels this far from white are ink
INK = 80
# Drawings are found on a grid of cells this many pixels wide, grown by this many cells so the
# strokes of one drawing join; a drawing covers this share of the page, at least this share of
# its width and height, and is no more inked than this, as a solid bar or box is
DRAWING_CELL = 12
DRAWING_GROW = 5
DRAWING_SHARE = (0.015, 0.85)
DRAWING_SIDE = 0.06
DRAWING_MAX_FILL = 0.6
# A drawing is taller than a line of displayed maths and narrower than the page, as a coloured
# block behind text is not
DRAWING_MIN_HEIGHT = 0.12
DRAWING_MAX_WIDTH = 0.9
# What OCR often makes of a bullet it reads as a character
BULLET_GUESSES = {"e", "©", "*", "«", "»", "o", "°", "+", "¢", "®", "@", "e@", "°e", "•", "·"}
BULLET = "\u2022"
# Letters that are words by themselves, as the "a" in a table of words is
WORDS_OF_ONE_LETTER = {"a", "i", "o"}


@dataclass(frozen=True)
class OcrWord:
    text: str
    # PDF points, bottom-left origin
    bbox: tuple[float, float, float, float]
    line: tuple[int, int, int]


def ocr_copy(source: Path, pages: list[int]) -> Path | None:
    # A copy of the PDF with a text layer on the given pages, made once per file and kept by
    # its contents; None when Tesseract is not installed
    if not pages or find_tesseract() is None:
        return None
    digest = hashlib.sha256(source.read_bytes())
    digest.update(",".join(str(page) for page in pages).encode("ascii"))
    folder = Path(tempfile.gettempdir()) / "a11y-ocr"
    target = folder / f"{digest.hexdigest()[:32]}.pdf"
    if target.exists():
        return target
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="a11y-ocr-") as temporary:
        partial = Path(temporary) / "ocr.pdf"
        shutil.copy2(source, partial)
        with pikepdf.open(partial, allow_overwriting_input=True) as pdf:
            for number in pages:
                words, drawings = read_page(source, number, Path(temporary))
                if words or drawings:
                    add_text_layer(pdf, pdf.pages[number - 1], words, drawings)
            pdf.save(partial)
        shutil.move(partial, target)
    return target


def read_page_words(source: Path, number: int, work: Path) -> list[OcrWord]:
    # The words Tesseract reads on one page, with their boxes in points
    return read_page(source, number, work)[0]


def read_page(
    source: Path, number: int, work: Path
) -> tuple[list[OcrWord], list[tuple[float, float, float, float]]]:
    # The words Tesseract reads on one page, and where it has drawings rather than text, both
    # with their boxes in points
    tesseract = find_tesseract()
    if tesseract is None:
        return [], []
    image = work / f"page_{number}.png"
    render_page(source, number, image, OCR_DPI)
    try:
        completed = subprocess.run(
            [tesseract, str(image), "stdout", "--psm", "3", "tsv"],
            capture_output=True,
            check=False,
            timeout=OCR_TIMEOUT_SECONDS * 3,
        )
    except (subprocess.SubprocessError, OSError):
        return [], []
    if completed.returncode != 0:
        return [], []
    box = page_box_points(source, number)
    scale = 72.0 / OCR_DPI
    pixels: list[tuple[int, int, int, int, str, tuple[int, int, int]]] = []
    for row in completed.stdout.decode("utf-8", errors="replace").splitlines()[1:]:
        fields = row.split("\t")
        if len(fields) < 12 or fields[0] != "5" or not fields[11].strip():
            continue
        if float(fields[10]) < MIN_CONFIDENCE:
            continue
        left, top, width, height = (int(value) for value in fields[6:10])
        line = (int(fields[2]), int(fields[3]), int(fields[4]))
        pixels.append((left, top, width, height, fields[11].strip(), line))
    with Image.open(image) as rendered:
        gray = rendered.convert("L")
        pixels = _with_bullets(gray, pixels)
        drawn = _drawings(gray, pixels)
    # A lone mark that is not a bullet, as OCR makes of specks and handwriting, says nothing
    pixels = [
        word
        for word in pixels
        if word[4] == BULLET or any(c.isalnum() for c in word[4]) or len(word[4]) > 1
    ]

    def points(left: float, top: float, right: float, bottom: float):
        return (
            box[0] + left * scale,
            box[3] - bottom * scale,
            box[0] + right * scale,
            box[3] - top * scale,
        )

    words = [
        OcrWord(text=text, bbox=points(left, top, left + width, top + height), line=line)
        for left, top, width, height, text, line in pixels
    ]
    return words, [points(*region) for region in drawn]


def _drawings(gray: Image.Image, words: list) -> list[tuple[int, int, int, int]]:
    # Ink that is not text: the page with every word blanked out, shrunk so nearby strokes
    # touch, split into connected regions. Those the size of a figure are drawings; a rule, a
    # line of maths whose symbols OCR did not read, and a solid bar or box behind text are not.
    whole = _cells(gray).load()
    page = gray.copy()
    for left, top, width, height, _, _ in words:
        pad = height // 3
        page.paste(255, (left - pad, top - pad, left + width + pad, top + height + pad))
    small = _cells(page)
    grown = small.filter(ImageFilter.MaxFilter(DRAWING_GROW))
    width, height = grown.size
    ink = small.load()
    seen = grown.load()
    regions: list[tuple[int, int, int, int]] = []
    for start_y in range(height):
        for start_x in range(width):
            if seen[start_x, start_y] != 255:
                continue
            x0, y0, x1, y1 = _flood(seen, start_x, start_y, width, height)
            # The grown region is wider than its ink by the growth on each side
            grow = DRAWING_GROW // 2
            x0, y0 = min(x0 + grow, x1), min(y0 + grow, y1)
            x1, y1 = max(x1 - grow, x0), max(y1 - grow, y0)
            inside = [(x, y) for y in range(y0, y1 + 1) for x in range(x0, x1 + 1)]
            # How solid the region is with its words left in, as a title bar is
            solid = sum(1 for x, y in inside if whole[x, y] == 255) / len(inside)
            if (
                DRAWING_SHARE[0] <= len(inside) / (width * height) <= DRAWING_SHARE[1]
                and DRAWING_SIDE * width <= x1 - x0 + 1 <= DRAWING_MAX_WIDTH * width
                and y1 - y0 + 1 >= DRAWING_MIN_HEIGHT * height
                and solid <= DRAWING_MAX_FILL
                and any(ink[x, y] == 255 for x, y in inside)
            ):
                cell = DRAWING_CELL
                regions.append((x0 * cell, y0 * cell, (x1 + 1) * cell, (y1 + 1) * cell))
    return regions


def _cells(image: Image.Image) -> Image.Image:
    # The image on a grid of cells, each inked or not
    size = (max(1, image.width // DRAWING_CELL), max(1, image.height // DRAWING_CELL))
    shrunk = image.resize(size, Image.Resampling.BOX)
    return shrunk.point(lambda v: 255 if v < 255 - INK // 4 else 0)


def _flood(seen, x: int, y: int, width: int, height: int) -> tuple[int, int, int, int]:
    # The box of the inked cells joined to (x, y), clearing them as it goes
    stack = [(x, y)]
    seen[x, y] = 0
    x0 = x1 = x
    y0 = y1 = y
    while stack:
        x, y = stack.pop()
        x0, x1, y0, y1 = min(x0, x), max(x1, x), min(y0, y), max(y1, y)
        for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if 0 <= nx < width and 0 <= ny < height and seen[nx, ny] == 255:
                seen[nx, ny] = 0
                stack.append((nx, ny))
    return x0, y0, x1, y1


def _with_bullets(gray: Image.Image, words: list) -> list:
    # A line that starts with a drawn bullet starts with one in its text, so it reads as a
    # list item: the bullet OCR took for a letter is corrected, and one it skipped is added
    lines: dict[tuple[int, int, int], list] = {}
    for word in words:
        lines.setdefault(word[5], []).append(word)
    result = []
    for line in lines.values():
        line.sort(key=lambda word: word[0])
        height = max(word[3] for word in line)
        first = line[0]
        # Any short "word" set apart from its line counts when it is solid ink, as no letter is
        guessed = first[4] in BULLET_GUESSES
        if (
            len(line) > 1
            and len(first[4]) <= 2
            and (guessed or first[4].casefold() not in WORDS_OF_ONE_LETTER)
            and not first[4].isdigit()
            and line[1][0] - (first[0] + first[2]) >= 0.4 * height
            and _solid_mark(gray, _box(first), height, BULLET_FILL if guessed else SOLID_FILL)
        ):
            line[0] = (*first[:4], BULLET, first[5])
        else:
            mark = _mark_before(gray, first, height)
            if mark is not None:
                left, top, right, bottom = mark
                line.insert(0, (left, top, right - left, bottom - top, BULLET, first[5]))
        result.extend(line)
    return result


def _box(word: tuple) -> tuple[int, int, int, int]:
    return word[0], word[1], word[0] + word[2], word[1] + word[3]


def _mark_before(gray: Image.Image, first: tuple, height: int) -> tuple[int, int, int, int] | None:
    # The ink just left of a line's first word, when it is one small solid mark
    left = max(0, int(first[0] - BULLET_REACH * height))
    right = int(first[0] - 0.1 * height)
    top, bottom = first[1], first[1] + first[3]
    middle = (top + bottom) // 2
    top, bottom = max(0, middle - height // 2), min(gray.height, middle + height // 2)
    if right - left < 2 or bottom - top < 2:
        return None
    region = gray.crop((left, top, right, bottom)).point(lambda v: 255 if v < 255 - INK else 0)
    found = region.getbbox()
    if found is None:
        return None
    box = (left + found[0], top + found[1], left + found[2], top + found[3])
    return box if _solid_mark(gray, box, height) else None


def _solid_mark(
    gray: Image.Image, box: tuple[int, int, int, int], height: int, fill: float = BULLET_FILL
) -> bool:
    width, tall = box[2] - box[0], box[3] - box[1]
    low, high = BULLET_SIZE[0] * height, BULLET_SIZE[1] * height
    if not (low <= width <= high and low <= tall <= high) or not 0.5 <= width / max(tall, 1) <= 2:
        return False
    ink = gray.crop(box).point(lambda v: 255 if v < 255 - INK else 0)
    histogram = ink.histogram()
    return histogram[255] / max(1, width * tall) >= fill


def _word_size(word: OcrWord) -> float | None:
    letters = set(word.text)
    if not any(character.isalnum() for character in letters):
        return None
    top = 0.72 if letters & TALL else 0.69 if letters & DOTTED else 0.5
    bottom = -0.21 if letters & DESCENDING else 0.0
    return (word.bbox[3] - word.bbox[1]) / (top - bottom)


def add_text_layer(
    pdf: pikepdf.Pdf,
    page: pikepdf.Page,
    words: list[OcrWord],
    drawings: list[tuple[float, float, float, float]] | None = None,
) -> None:
    # Each line's words as invisible text (rendering mode 3), one size for the line so it
    # reads as one line, each word stretched across the box it was read from
    resources = page.obj.get("/Resources")
    if not isinstance(resources, Dictionary):
        resources = page.obj.Resources = Dictionary()
    fonts = resources.get("/Font")
    if not isinstance(fonts, Dictionary):
        fonts = resources.Font = Dictionary()
    fonts[FONT_NAME] = pdf.make_indirect(
        Dictionary(
            Type=Name.Font,
            Subtype=Name.Type1,
            BaseFont=Name.Courier,
            Encoding=Name.WinAnsiEncoding,
            FirstChar=32,
            LastChar=255,
            Widths=pikepdf.Array([int(GLYPH_WIDTH * 1000)] * 224),
        )
    )
    lines: dict[tuple[int, int, int], list[OcrWord]] = {}
    for word in words:
        lines.setdefault(word.line, []).append(word)
    commands = ["q", "BT", "3 Tr"]
    for line in lines.values():
        bottom = min(word.bbox[1] for word in line)
        top = max(word.bbox[3] for word in line)
        estimates = sorted(size for word in line if (size := _word_size(word)) is not None)
        size = estimates[len(estimates) // 2] if estimates else (top - bottom) * LINE_SIZE
        size = max(1.0, size)
        descends = any(set(word.text) & DESCENDING for word in line)
        baseline = bottom + (0.21 * size if descends else 0.0)
        for word in line:
            text = word.text.encode("cp1252", errors="replace")
            width = word.bbox[2] - word.bbox[0]
            stretch = 100.0 * width / max(1e-3, len(text) * GLYPH_WIDTH * size)
            commands += [
                f"{FONT_NAME} {size:.2f} Tf",
                f"{stretch:.2f} Tz",
                f"1 0 0 1 {word.bbox[0]:.2f} {baseline:.2f} Tm",
                f"{pikepdf.String(text).unparse().decode('latin-1')} Tj",
            ]
    commands += ["ET", "Q"]
    if drawings:
        # Each drawing is marked by a fully transparent picture over it, which draws nothing
        # but gives the figure content to be tagged and described
        xobjects = resources.get("/XObject")
        if not isinstance(xobjects, Dictionary):
            xobjects = resources.XObject = Dictionary()
        mask = pdf.make_stream(
            b"\x00",
            Type=Name.XObject,
            Subtype=Name.Image,
            Width=1,
            Height=1,
            ColorSpace=Name.DeviceGray,
            BitsPerComponent=8,
        )
        xobjects[ANCHOR_NAME] = pdf.make_stream(
            b"\x00",
            Type=Name.XObject,
            Subtype=Name.Image,
            Width=1,
            Height=1,
            ColorSpace=Name.DeviceGray,
            BitsPerComponent=8,
            SMask=mask,
        )
        for left, bottom, right, top in drawings:
            commands += [
                f"{DRAWING_TAG} BMC q {right - left:.2f} 0 0 {top - bottom:.2f} {left:.2f} "
                f"{bottom:.2f} cm {ANCHOR_NAME} Do Q EMC"
            ]
    # The page's own drawing is closed off first, so a transformation it leaves behind cannot
    # move the words
    page.contents_add(pdf.make_stream(b"q\n"), prepend=True)
    layer = "\n".join(["Q", *commands]).encode("latin-1")
    page.contents_add(pdf.make_stream(layer), prepend=False)
