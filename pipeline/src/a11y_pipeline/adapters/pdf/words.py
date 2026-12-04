import re
import subprocess
from pathlib import Path
from xml.etree import ElementTree

from a11y_pipeline.adapters.pdf.content import Bbox
from a11y_pipeline.adapters.pdf.layout import Word

# The words on every page, read by Poppler. Decoding a PDF's text needs each font's encoding
# tables; Poppler already does that well, so its words are matched to the drawn text runs by
# position instead of decoding the runs here.


# Glyphs a font gives no character for come out as control characters, which XML does not
# allow; each becomes the replacement character so the word still counts as drawn
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
WORDS_TIMEOUT_SECONDS = 300


class WordsError(RuntimeError):
    pass


def read_words(pdf_path: Path, page_boxes: list[Bbox]) -> list[list[Word]]:
    # Words per page, in page coordinates with the bottom-left origin the drawing uses
    try:
        completed = subprocess.run(
            ["pdftotext", "-bbox", str(pdf_path), "-"],
            capture_output=True,
            check=False,
            text=True,
            timeout=WORDS_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as error:
        raise WordsError("pdftotext took too long") from error
    if completed.returncode != 0:
        detail = completed.stderr.strip() or completed.stdout.strip()
        raise WordsError(f"pdftotext failed: {detail}")
    try:
        root = ElementTree.fromstring(CONTROL.sub("\ufffd", completed.stdout))
    except ElementTree.ParseError as error:
        raise WordsError("pdftotext returned invalid XML") from error
    pages: list[list[Word]] = []
    for node in root.iter():
        if node.tag.endswith("page"):
            pages.append([])
        elif node.tag.endswith("word") and pages:
            box = page_boxes[len(pages) - 1] if len(pages) <= len(page_boxes) else None
            if box is None:
                continue
            text = "".join(node.itertext()).strip()
            x0, y0 = float(node.attrib["xMin"]), float(node.attrib["yMin"])
            x1, y1 = float(node.attrib["xMax"]), float(node.attrib["yMax"])
            # Poppler measures from the top-left corner of the page
            pages[-1].append(
                Word(text=text, bbox=(box[0] + x0, box[3] - y1, box[0] + x1, box[3] - y0))
            )
    while len(pages) < len(page_boxes):
        pages.append([])
    return pages
