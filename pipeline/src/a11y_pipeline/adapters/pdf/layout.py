import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Literal

from a11y_pipeline.adapters.pdf.content import Bbox, PageContent, Piece
from a11y_pipeline.adapters.pdf.ocr import DRAWING_TAG
from a11y_pipeline.analysis.reading_order import Unit, plan_reading_order

# Reading a page's layout from where its pieces sit: which drawn things are content and which
# are decoration, how text runs form lines, paragraphs, list items and headings, which
# pictures and drawings are figures, and in what order it all reads. No model is involved;
# where a rule is not sure, the page records why, so a reviewer can look at those pages first.

Role = Literal["heading", "paragraph", "list_item", "figure", "formula", "table"]

# Text repeated in the same place on this share of pages, near the top or bottom, is a running
# header, footer or page number
REPEAT_SHARE = 0.4
REPEAT_MIN_PAGES = 3
EDGE_BAND = 0.12
# Pictures and drawings smaller than this share of the page are marks such as bullets or
# icons; larger than this share they are the page background
SMALL_SHARE = 0.004
BACKGROUND_SHARE = 0.85
FIGURE_MIN_SHARE = 0.01
# A drawing is a diagram when this many touching painted paths form it
DIAGRAM_MIN_PATHS = 4
# Pictures and drawings closer than this many points are parts of one figure
FIGURE_JOIN_GAP = 3.0
# A picture covering this share of a page with only invisible text on it is a scanned page
SCAN_SHARE = 0.85
# Text this much larger than body text is a heading candidate; a little larger is borderline
HEADING_RATIO = 1.2
BORDERLINE_RATIO = 1.1
HEADING_MAX_WORDS = 20
# A line of mostly math-font glyphs is a formula; between these shares it is uncertain
FORMULA_SHARE = 0.55
FORMULA_UNSURE_SHARE = 0.35
CENTRED_FORMULA_SHARE = 0.2
# Sub- and superscripts and limits are this much smaller than their line and only a few glyphs
SCRIPT_RATIO = 0.8
SCRIPT_MAX_GLYPHS = 8
# Cells of a table row are further apart than this share of the font size; words in prose are
# about a third of it
CELL_GAP = 0.9
# A table is ruled by horizontal lines at least this many body sizes wide; its columns are
# separated by gaps of at least this share of the body size, where no word crosses
TABLE_RULE_WIDTH = 3.0
COLUMN_GAP = 0.8
# Most of a table's cells hold something
TABLE_FILLED_SHARE = 0.5
# A figure holding more words than this is a framed text region, not a labelled picture
LABEL_MAX_WORDS = 30
MATH_FONT = re.compile(
    r"^(CMMI|CMSY|CMEX|CMBSY|MSAM|MSBM|EUFM|EUSM|EUEX|RSFS|STMARY|WASY|ESINT|LMMATH|"
    r"LATINMODERNMATH|STIXMATH|STIXTWOMATH|CAMBRIAMATH|SYMBOL|MTMI|MTSY|MTEX|TXMI|TXSY|"
    r"PXMI|PXSY|FDSYMBOL)",
    re.IGNORECASE,
)
# Computer Modern's upright roman, which TeX uses inside maths
UPRIGHT_MATH = re.compile(r"^(CMR\d|LMROMAN\d+-REGULAR)", re.IGNORECASE)
BULLET = re.compile(r"^[•▪▫◦–—‣▶►■□○·*\-]$")
LONE_LABEL = re.compile(r"^(\d{1,2}|[a-zA-Z])$")
NUMBERED = re.compile(r"^(\(?\d{1,2}[.)]|\(?[a-z][.)]|\(?[ivx]{1,4}[.)])$", re.IGNORECASE)


# Block identifiers name their page and role, as p3-fig1
ID_PREFIX: dict[str, str] = {
    "heading": "h",
    "paragraph": "p",
    "list_item": "li",
    "figure": "fig",
    "formula": "eq",
    "table": "tbl",
}


@dataclass(frozen=True)
class Word:
    text: str
    bbox: Bbox


@dataclass
class Block:
    id: str
    role: Role
    pieces: list[int]
    bbox: Bbox
    text: str = ""
    font_size: float = 0.0
    # A heading's level, or a list item's nesting depth from 1
    level: int = 0
    list_id: str | None = None
    # The words drawn on a figure, which its description should agree with
    labels: list[str] = field(default_factory=list)
    stored: int = 0
    # A table's pieces, cell by cell in rows, and how many of its first rows are headers
    cells: list[list[list[tuple[int, int, int]]]] = field(default_factory=list)
    header_rows: int = 0


@dataclass
class PageLayout:
    number: int
    blocks: list[Block]
    artifacts: list[int]
    order_decision: str
    review_reasons: list[str] = field(default_factory=list)
    title_id: str | None = None


@dataclass
class DocumentLayout:
    pages: list[PageLayout]
    body_size: float
    slides: bool


@dataclass
class _Line:
    pieces: list[Piece]
    bbox: Bbox
    size: float
    words: list[Word]
    math_share: float
    marker: Piece | None = None
    item: bool = False
    centred: bool = False


def analyze_document(pages: list[PageContent], words: list[list[Word]]) -> DocumentLayout:
    # The layout of every page; headers, footers and logos are found across pages
    assigned = [
        _assign_words(page, page_words) for page, page_words in zip(pages, words, strict=True)
    ]
    body = _body_size(pages)
    repeated = _repeated_pieces(pages, assigned)
    slides = _looks_like_slides(pages)
    upright = _upright_math(pages)
    layouts = [
        _analyze_page(
            number, page, assigned[number - 1], repeated[number - 1], body, slides, upright
        )
        for number, page in enumerate(pages, start=1)
    ]
    _assign_heading_levels(layouts)
    return DocumentLayout(pages=layouts, body_size=body, slides=slides)


def _analyze_page(
    number: int,
    page: PageContent,
    words: dict[int, list[Word]],
    repeated: set[int],
    body: float,
    slides: bool,
    upright: re.Pattern[str] | None = None,
) -> PageLayout:
    area = _area(page.page_box)
    artifacts: set[int] = set(repeated)
    reasons: list[str] = []
    pieces = [piece for piece in page.pieces if piece.index not in artifacts]
    markers: list[Piece] = []
    seeds: list[list[Piece]] = []
    scan = _scan_page(page.pieces, area)
    for piece in pieces:
        if (
            piece.bbox is None
            or piece.kind == "shading"
            or not _touch(piece.bbox, page.page_box, 0.0)
            or (scan and piece.kind == "image" and piece.tag != DRAWING_TAG)
        ):
            # A scan's pictures, the page and any layers a scanner splits it into, are the
            # picture of the page whose text OCR read
            # Nothing drawn off the page can be seen, so none of it is read either
            artifacts.add(piece.index)
        elif piece.kind == "image" or (piece.kind == "form" and not piece.form_has_text):
            share = _area(piece.bbox) / area
            if share >= BACKGROUND_SHARE:
                artifacts.add(piece.index)
            elif share < SMALL_SHARE:
                markers.append(piece)
            elif share < FIGURE_MIN_SHARE:
                artifacts.add(piece.index)
            else:
                seeds.append([piece])
    paths = [
        piece
        for piece in pieces
        if piece.kind == "path" and piece.bbox is not None and piece.index not in artifacts
    ]
    text_pieces = [piece for piece in pieces if piece.kind == "text" and piece.bbox is not None]
    short_labels = [
        piece
        for piece in pieces
        if piece.kind == "text"
        and piece.bbox is not None
        and 0 < len(words.get(piece.index, [])) <= 3
    ]
    connectors: list[list[Piece]] = []
    grids: list[Bbox] = []
    for cluster in _clusters(paths, 2.0):
        box = _union([piece.bbox for piece in cluster])
        share = _area(box) / area
        if len(cluster) >= DIAGRAM_MIN_PATHS and _only_rules(cluster):
            # Straight horizontal and vertical lines frame or underline text, or rule a table
            artifacts.update(piece.index for piece in cluster)
            if _is_ruled_grid(cluster):
                reasons.append("table")
                grids.append(box)
        elif len(cluster) >= DIAGRAM_MIN_PATHS and FIGURE_MIN_SHARE <= share < BACKGROUND_SHARE:
            if _is_frame(cluster, box, text_pieces):
                # A box drawn behind text, as a coloured block on a slide, is decoration
                artifacts.update(piece.index for piece in cluster)
            else:
                seeds.append(cluster)
        elif (
            share >= SMALL_SHARE
            and share < FIGURE_MIN_SHARE * 5
            and _holds_label(box, short_labels)
        ):
            # A small shape around a short label is a node of a diagram
            seeds.append(cluster)
        elif len(cluster) <= 2 and share < SMALL_SHARE and _squarish(box):
            markers.extend(cluster)
        else:
            connectors.append(cluster)
    for cluster in connectors:
        # A line or arrow that reaches a figure is part of it; any other is decoration
        box = _union([piece.bbox for piece in cluster])
        reached = [seed for seed in seeds if _touch(box, _union([p.bbox for p in seed]), 3.0)]
        if reached and len(cluster) < DIAGRAM_MIN_PATHS:
            # An arrow between boxes joins them into one diagram
            joined = [piece for seed in reached for piece in seed] + cluster
            seeds = [seed for seed in seeds if not any(seed is r for r in reached)] + [joined]
        else:
            artifacts.update(piece.index for piece in cluster)
    figures = _merge_figures(seeds)
    if any(len(figure) > 1 and len({p.kind for p in figure}) > 1 for figure in figures):
        reasons.append("figure_merged")
    text = [
        piece
        for piece in pieces
        if piece.bbox is not None
        and (piece.kind == "text" or (piece.kind == "form" and piece.form_has_text))
        and piece.index not in artifacts
    ]
    blocks: list[Block] = []
    labels: dict[int, list[Piece]] = {index: [] for index in range(len(figures))}
    loose: list[Piece] = []
    for piece in text:
        inside = _figure_holding(piece, figures, body)
        if inside is None:
            loose.append(piece)
        else:
            labels[inside].append(piece)
    for index, figure in enumerate(figures):
        drawn = labels[index]
        label_words = [word for piece in drawn for word in words.get(piece.index, [])]
        if len(label_words) > LABEL_MAX_WORDS:
            # A box drawn around text: the text stays text and the frame is decoration
            loose.extend(drawn)
            artifacts.update(piece.index for piece in figure if piece.kind == "path")
            figure = [piece for piece in figure if piece.kind != "path"]
            if not figure:
                continue
            drawn = []
            label_words = []
        members = figure + drawn
        blocks.append(
            Block(
                id=f"p{number}-{ID_PREFIX['figure']}{index + 1}",
                role="figure",
                pieces=sorted(piece.index for piece in members),
                bbox=_union([piece.bbox for piece in members]),
                labels=_unique(word.text for word in label_words),
                stored=min(piece.index for piece in members),
            )
        )
    lines = _lines(loose, words, page.page_box, upright)
    # Text with no readable words, such as a slide's navigation symbols, says nothing aloud
    for line in [line for line in lines if not line.words]:
        artifacts.update(piece.index for piece in line.pieces)
        lines.remove(line)
    used_markers = _attach_markers(lines, markers)
    artifacts.update(piece.index for piece in markers if piece.index not in used_markers)
    if lines and all(piece.invisible for line in lines for piece in line.pieces):
        # Text read from a scan by OCR: its fonts and marks say nothing, so the review looks
        reasons.append("ocr")
    drawn = {piece.index for figure in figures for piece in figure}
    tables, lines = _tables(
        number,
        lines,
        words,
        _rules([piece for piece in paths if piece.index not in drawn], body),
        _verticals(paths),
        [piece.bbox for piece in paths if piece.bbox is not None and piece.index not in drawn],
        grids,
        body,
    )
    blocks.extend(tables)
    if not tables and _looks_tabular([word for line in lines for word in line.words], body):
        reasons.append("table")
    elif tables:
        reasons = [reason for reason in reasons if reason != "table"]
    borderline: set[str] = set()
    blocks.extend(_join_formula_parts(_text_blocks(number, lines, body, reasons, borderline)))
    title_id = _slide_title(blocks, page, body, slides)
    borderline -= {title_id} | _promote_labels(blocks, borderline)
    if borderline:
        reasons.append("heading")
    _mark_lists(number, blocks)
    ordered, decision = _reading_order(blocks, page, title_id)
    if decision == "unclear":
        reasons.append("reading_order")
    return PageLayout(
        number=number,
        blocks=ordered,
        artifacts=sorted(artifacts),
        order_decision=decision,
        review_reasons=_unique(reasons),
        title_id=title_id,
    )


def _assign_words(page: PageContent, words: list[Word]) -> dict[int, list[Word]]:
    # Each word Poppler reads belongs to the text piece that drew it; the smallest piece
    # holding its centre wins
    holders = [
        piece
        for piece in page.pieces
        if piece.bbox is not None and (piece.kind == "text" or piece.form_has_text)
    ]
    found: dict[int, list[Word]] = {}
    for word in words:
        x = (word.bbox[0] + word.bbox[2]) / 2
        y = (word.bbox[1] + word.bbox[3]) / 2
        inside = [piece for piece in holders if _contains(piece.bbox, x, y, 1.0)]
        if not inside:
            continue
        holder = min(inside, key=lambda piece: _area(piece.bbox))
        found.setdefault(holder.index, []).append(word)
    return found


def _upright_math(pages: list[PageContent]) -> re.Pattern[str] | None:
    # TeX sets the letters, digits and brackets of maths upright in Computer Modern Roman. When
    # the text itself is set in a sans serif, as Beamer's is, those upright glyphs are maths too
    families: Counter[str] = Counter()
    for page in pages:
        for piece in page.pieces:
            if piece.kind == "text" and not piece.invisible:
                families[re.sub(r"\d+$", "", piece.font_name.upper())] += piece.glyphs
    if not families:
        return None
    main = families.most_common(1)[0][0]
    if main.startswith("CMSS") or main.startswith("LMSANS"):
        return UPRIGHT_MATH
    return None


def _body_size(pages: list[PageContent]) -> float:
    # The most common size of visible text, counted by glyphs; in a scan, of the text layer
    # its OCR left
    sizes: Counter[float] = Counter()
    hidden: Counter[float] = Counter()
    for page in pages:
        for piece in page.pieces:
            if piece.kind == "text" and piece.font_size > 0:
                counted = hidden if piece.invisible else sizes
                counted[round(piece.font_size * 2) / 2] += piece.glyphs
    sizes = sizes or hidden
    return sizes.most_common(1)[0][0] if sizes else 10.0


def _looks_like_slides(pages: list[PageContent]) -> bool:
    # Landscape pages, as slide decks and their PDF exports are
    wide = [
        page
        for page in pages
        if page.page_box[2] - page.page_box[0] > page.page_box[3] - page.page_box[1]
    ]
    return bool(pages) and len(wide) >= 0.8 * len(pages)


def _repeated_pieces(
    pages: list[PageContent], words: list[dict[int, list[Word]]]
) -> list[set[int]]:
    # Running headers, footers, page numbers, logos and backgrounds: drawn in the same place on
    # many pages. A large drawing repeated mid-page is left alone, as a figure kept across the
    # steps of an animated slide is.
    found: list[set[int]] = [set() for _ in pages]
    if len(pages) < REPEAT_MIN_PAGES:
        return found
    seen: dict[tuple, list[tuple[int, int]]] = {}
    for number, page in enumerate(pages):
        height = page.page_box[3] - page.page_box[1]
        area = _area(page.page_box)
        for piece in page.pieces:
            if piece.bbox is None:
                continue
            near_edge = (
                piece.bbox[3] - page.page_box[1] < EDGE_BAND * height
                or page.page_box[3] - piece.bbox[1] < EDGE_BAND * height
            )
            share = _area(piece.bbox) / area
            if piece.kind == "text" or piece.form_has_text:
                if not near_edge:
                    continue
                text = " ".join(word.text for word in words[number].get(piece.index, []))
                key: tuple = (
                    "text",
                    _grid(piece.bbox[0]),
                    _grid(piece.bbox[1]),
                    re.sub(r"\d+", "#", text),
                )
            elif near_edge or share < 3 * SMALL_SHARE or share >= 0.5:
                key = (piece.kind, *(_grid(value) for value in piece.bbox))
            else:
                continue
            seen.setdefault(key, []).append((number, piece.index))
    for places in seen.values():
        pages_with = {number for number, _ in places}
        if len(pages_with) >= max(REPEAT_MIN_PAGES, REPEAT_SHARE * len(pages)):
            for number, index in places:
                found[number].add(index)
    return found


def _lines(
    pieces: list[Piece],
    words: dict[int, list[Word]],
    page_box: Bbox,
    upright: re.Pattern[str] | None = None,
) -> list[_Line]:
    # Runs side by side on one baseline band form a line. A superscript or subscript overlaps
    # the band, so it joins its line instead of starting one of its own.
    lines: list[list[Piece]] = []
    for piece in sorted(pieces, key=lambda p: (-_middle_y(p.bbox), p.bbox[0])):
        for line in lines:
            reference = max(line, key=lambda p: p.glyphs)
            if _same_line(reference, piece) and _near_horizontally(line, piece):
                line.append(piece)
                break
        else:
            lines.append([piece])
    lines = _join_scripts(lines)
    middle = (page_box[0] + page_box[2]) / 2
    width = page_box[2] - page_box[0]
    result = []
    for line in lines:
        line.sort(key=lambda p: p.bbox[0])
        main = max(line, key=lambda p: p.glyphs)
        glyphs = sum(p.glyphs for p in line) or 1
        math = sum(
            p.glyphs
            for p in line
            if MATH_FONT.match(p.font_name) or (upright and upright.match(p.font_name))
        )
        line_words = [word for p in line for word in words.get(p.index, [])]
        line_words.sort(key=lambda word: word.bbox[0])
        box = _union([p.bbox for p in line])
        centred = (
            abs((box[0] + box[2]) / 2 - middle) < 0.08 * width and box[2] - box[0] < 0.7 * width
        )
        result.append(
            _Line(
                pieces=line,
                bbox=box,
                size=main.font_size,
                words=line_words,
                math_share=math / glyphs,
                centred=centred,
            )
        )
    result.sort(key=lambda line: -line.bbox[3])
    return result


def _join_scripts(lines: list[list[Piece]]) -> list[list[Piece]]:
    # Small text just above or below a line, such as the limits under "arg max", belongs to it
    joined = True
    while joined:
        joined = False
        for small in lines:
            size = _main_size(small)
            for line in lines:
                if line is small:
                    continue
                main = _main_size(line)
                glyphs = sum(piece.glyphs for piece in small)
                if size > SCRIPT_RATIO * main or glyphs > SCRIPT_MAX_GLYPHS:
                    continue
                box, other = _union([p.bbox for p in small]), _union([p.bbox for p in line])
                overlaps = box[0] < other[2] and other[0] < box[2]
                gap = max(other[1] - box[3], box[1] - other[3])
                if overlaps and gap < 0.5 * main:
                    line.extend(small)
                    lines.remove(small)
                    joined = True
                    break
            if joined:
                break
    return lines


def _main_size(line: list[Piece]) -> float:
    # The size of the run with the most glyphs, so a large bullet does not count as the text
    return max(line, key=lambda piece: piece.glyphs).font_size


def _rules(paths: list[Piece], body: float) -> list[Bbox]:
    # Thin horizontal lines wide enough to rule a table
    return [
        piece.bbox
        for piece in paths
        if piece.bbox is not None
        and piece.bbox[3] - piece.bbox[1] < 2.5
        and piece.bbox[2] - piece.bbox[0] >= TABLE_RULE_WIDTH * body
    ]


def _tables(
    number: int,
    lines: list[_Line],
    words: dict[int, list[Word]],
    rules: list[Bbox],
    verticals: list[Bbox],
    drawings: list[Bbox],
    grids: list[Bbox],
    body: float,
) -> tuple[list[Block], list[_Line]]:
    # Text between horizontal rules of one width, as booktabs draws, or inside a ruled grid,
    # whose words fall into columns, is a table. Lines it takes are no longer read as text.
    blocks: list[Block] = []
    remaining = list(lines)
    ruled = [
        (region, inner)
        for region, inner in _ruled_regions(rules, lines)
        if (inner or not _boxed(region, verticals)) and not _crossed(region, drawings)
    ]
    for region, inner in [*ruled, *((grid, []) for grid in grids)]:
        inside = [line for line in remaining if _contains(region, *_centre(line.bbox), 2.0)]
        table = _table(inside, words, inner, body)
        if table is None:
            continue
        cells, texts, header_rows = table
        pieces = sorted({ref[0] for row in cells for cell in row for ref in cell})
        blocks.append(
            Block(
                id=f"p{number}-{ID_PREFIX['table']}{len(blocks) + 1}",
                role="table",
                pieces=pieces,
                bbox=_union([line.bbox for line in inside]),
                text="\n".join(" | ".join(row) for row in texts),
                font_size=max(line.size for line in inside),
                stored=min(pieces),
                cells=cells,
                header_rows=header_rows,
            )
        )
        remaining = [line for line in remaining if line not in inside]
    return blocks, remaining


def _verticals(paths: list[Piece]) -> list[Bbox]:
    return [
        piece.bbox
        for piece in paths
        if piece.bbox is not None
        and piece.bbox[2] - piece.bbox[0] < 2.5
        and piece.bbox[3] - piece.bbox[1] > 2.5
    ]


def _boxed(region: Bbox, verticals: list[Bbox]) -> bool:
    # Two rules closed by lines down both sides frame one thing, as \boxed draws round an
    # equation; a table's rules have no sides, or lines inside it too
    def side(x: float) -> bool:
        return any(
            abs((v[0] + v[2]) / 2 - x) <= 4 and v[1] <= region[1] + 4 and v[3] >= region[3] - 4
            for v in verticals
        )

    return side(region[0]) and side(region[2])


def _crossed(region: Bbox, drawings: list[Bbox]) -> bool:
    # A curve or shape that runs into the region and out past its rules makes it part of a
    # plot, as the dashed guide lines of a graph are; a table's shading stays inside it
    for box in drawings:
        if min(box[2] - box[0], box[3] - box[1]) < 2.5:
            continue
        inside = (
            box[0] < region[2] and box[2] > region[0] and box[1] < region[3] and box[3] > region[1]
        )
        if inside and (box[1] < region[1] - 4 or box[3] > region[3] + 4):
            return True
    return False


def _ruled_regions(rules: list[Bbox], lines: list[_Line]) -> list[tuple[Bbox, list[float]]]:
    # Rules of the same width stacked with text between them; a gap with no text between two
    # rules ends one table and starts the next. Returns each region and the heights of the
    # rules inside it.
    groups: list[list[Bbox]] = []
    for rule in sorted(rules, key=lambda box: -box[3]):
        for group in groups:
            if abs(group[0][0] - rule[0]) <= 4 and abs(group[0][2] - rule[2]) <= 4:
                group.append(rule)
                break
        else:
            groups.append([rule])
    regions: list[tuple[Bbox, list[float]]] = []
    for group in groups:
        run: list[Bbox] = [group[0]]
        for upper, lower in zip(group, group[1:], strict=False):
            between = [
                line
                for line in lines
                if upper[0] - 2 <= _centre(line.bbox)[0] <= upper[2] + 2
                and lower[3] < _centre(line.bbox)[1] < upper[1]
            ]
            if between:
                run.append(lower)
                continue
            if len(run) >= 2:
                regions.append(_rule_region(run))
            run = [lower]
        if len(run) >= 2:
            regions.append(_rule_region(run))
    return regions


def _rule_region(run: list[Bbox]) -> tuple[Bbox, list[float]]:
    box = (min(r[0] for r in run), run[-1][1], max(r[2] for r in run), run[0][3])
    return box, [(r[1] + r[3]) / 2 for r in run[1:-1]]


Ref = tuple[int, int, int]


def _table(
    lines: list[_Line], words: dict[int, list[Word]], inner: list[float], body: float
) -> tuple[list[list[list[Ref]]], list[list[str]], int] | None:
    # The table's cells: columns are runs of words with wide empty gaps between them; a row
    # starts with each line whose first column holds something, and a line that leaves it
    # empty continues the row above, as a wrapped cell does. A cell holds runs of text as
    # (piece, first, last): the strings first to last of a piece's TJ array, last -1 for the
    # end, as one run TeX draws across a whole row is split between its cells.
    pieces = [piece for line in lines for piece in line.pieces]
    spans = sorted(
        (word.bbox[0], word.bbox[2]) for piece in pieces for word in words.get(piece.index, [])
    )
    if not spans:
        return None
    columns = [list(spans[0])]
    for left, right in spans[1:]:
        if left - columns[-1][1] < COLUMN_GAP * body:
            columns[-1][1] = max(columns[-1][1], right)
        else:
            columns.append([left, right])
    if len(columns) < 2:
        return None
    placed: list[tuple[float, int, Ref, str]] = []
    for piece in pieces:
        piece_words = words.get(piece.index, [])
        found = {_column(columns, _centre(word.bbox)[0]) for word in piece_words} or {
            _column(columns, _centre(piece.bbox)[0])
        }
        y = _centre(piece.bbox)[1]
        if len(found) == 1:
            text = " ".join(word.text for word in piece_words)
            placed.append((y, found.pop(), (piece.index, 0, -1), text))
            continue
        parts = _split(piece, columns)
        if parts is None:
            # A run drawn across two columns that cannot be split between cells
            return None
        for column, first, last, left, right in parts:
            text = " ".join(
                word.text for word in piece_words if left - 1 <= _centre(word.bbox)[0] <= right + 1
            )
            placed.append((y, column, (piece.index, first, last), text))
    rows: list[list[list[Ref]]] = []
    texts: list[list[str]] = []
    tops: list[float] = []
    for y, column, ref, text in sorted(placed, key=lambda item: (-item[0], item[1])):
        same_line = rows and abs(tops[-1] - y) < 0.4 * body
        line_columns = {c for other, c, _, _ in placed if abs(other - y) < 0.4 * body}
        if not same_line and (not rows or 0 in line_columns):
            rows.append([[] for _ in columns])
            texts.append(["" for _ in columns])
            tops.append(y)
        elif not same_line:
            tops[-1] = y
        rows[-1][column].append(ref)
        texts[-1][column] = f"{texts[-1][column]} {text}".strip()
    filled = sum(bool(cell) for row in rows for cell in row)
    if len(rows) < 2 or filled < TABLE_FILLED_SHARE * len(rows) * len(columns):
        return None
    header_rows = 0
    fonts = {piece.index: piece.font_name for piece in pieces}
    if inner:
        header_rows = sum(1 for top in tops if top > max(inner))
        if header_rows > 2 or header_rows == len(rows):
            header_rows = 0
    elif _bold(fonts, rows[0]) and not _bold(fonts, rows[1]):
        header_rows = 1
    return rows, texts, header_rows


def _split(
    piece: Piece, columns: list[list[float]]
) -> list[tuple[int, int, int, float, float]] | None:
    # A TJ run's strings grouped by the column each is drawn in, as (column, first, last, left,
    # right); None when a string crosses a column gap or the run is not a TJ array
    if not piece.spans:
        return None
    groups: list[list[tuple[int, float, float]]] = []
    columns_of: list[int] = []
    for span in piece.spans:
        column = _column(columns, (span[1] + span[2]) / 2)
        if _column(columns, span[1] + 0.5) != _column(columns, span[2] - 0.5):
            return None
        if columns_of and columns_of[-1] == column:
            groups[-1].append(span)
        else:
            groups.append([span])
            columns_of.append(column)
    if len(set(columns_of)) != len(columns_of):
        return None
    parts = []
    for number, group in enumerate(groups):
        first = 0 if number == 0 else group[0][0]
        last = -1 if number == len(groups) - 1 else groups[number + 1][0][0] - 1
        parts.append(
            (columns_of[number], first, last, min(s[1] for s in group), max(s[2] for s in group))
        )
    return parts


def _column(columns: list[list[float]], x: float) -> int:
    return min(
        range(len(columns)),
        key=lambda c: (
            0.0
            if columns[c][0] <= x <= columns[c][1]
            else min(abs(x - columns[c][0]), abs(x - columns[c][1]))
        ),
    )


def _bold(fonts: dict[int, str], row: list[list[Ref]]) -> bool:
    names = [fonts[ref[0]] for cell in row for ref in cell]
    return bool(names) and all(re.search(r"bold|BX|Black|Heavy|Semibold", n, re.I) for n in names)


def _centre(box: Bbox) -> tuple[float, float]:
    return (box[0] + box[2]) / 2, (box[1] + box[3]) / 2


def _looks_tabular(words: list[Word], body: float) -> bool:
    # A table row has wide gaps between its cells, where prose has single spaces. Three rows
    # whose cells start at the same places look like a table. Rows are whole baselines, as a
    # table's cells can be far apart.
    rows: list[list[Word]] = []
    for word in sorted(words, key=lambda w: -_middle_y(w.bbox)):
        for row in rows:
            if abs(_middle_y(row[0].bbox) - _middle_y(word.bbox)) < 0.3 * body:
                row.append(word)
                break
        else:
            rows.append([word])
    starts = [_cell_starts(sorted(row, key=lambda w: w.bbox[0]), body) for row in rows]
    starts = [cells for cells in starts if len(cells) >= 3]
    return any(sum(len(row & other) >= 2 for other in starts) >= 3 for row in starts)


def _cell_starts(row: list[Word], body: float) -> set[int]:
    # Where each cell of a row starts: its first word, and every word after a wide gap
    cells = {round(row[0].bbox[0] / 4)}
    for before, word in zip(row, row[1:], strict=False):
        if word.bbox[0] - before.bbox[2] > CELL_GAP * body:
            cells.add(round(word.bbox[0] / 4))
    return cells


def _same_line(reference: Piece, piece: Piece) -> bool:
    low = max(reference.bbox[1], piece.bbox[1])
    high = min(reference.bbox[3], piece.bbox[3])
    smaller = min(reference.bbox[3] - reference.bbox[1], piece.bbox[3] - piece.bbox[1]) or 1.0
    return (high - low) / smaller >= 0.3


def _near_horizontally(line: list[Piece], piece: Piece) -> bool:
    size = max(p.font_size for p in line) or piece.font_size or 10.0
    left = min(p.bbox[0] for p in line)
    right = max(p.bbox[2] for p in line)
    return piece.bbox[0] - right <= 2.0 * size and left - piece.bbox[2] <= 2.0 * size


def _attach_markers(lines: list[_Line], markers: list[Piece]) -> set[int]:
    # A small mark just left of a line's first word, or a bullet character, starts a list item
    used: set[int] = set()
    for line in lines:
        first = line.words[0].text if line.words else ""
        if BULLET.match(first) or (NUMBERED.match(first) and len(line.words) > 1):
            line.item = True
            continue
        lead = line.pieces[0]
        if (
            len(line.words) > 1
            and LONE_LABEL.match(first)
            and lead.glyphs <= 2
            and lead.font_size <= 0.75 * line.size
            and line.words[1].bbox[0] - line.words[0].bbox[2] >= 0.6 * line.size
        ):
            # A small number set apart from the text after it labels an item, as in a
            # numbered list whose numbers sit in drawn circles
            line.item = True
            continue
        for marker in markers:
            if marker.index in used:
                continue
            # A number drawn inside the mark, as Beamer's numbered balls are, is the mark's own
            outside = [
                word
                for word in line.words
                if not _contains(
                    marker.bbox, (word.bbox[0] + word.bbox[2]) / 2, _middle_y(word.bbox), 0.5
                )
            ]
            start = min((word.bbox[0] for word in outside), default=line.bbox[0])
            gap = start - marker.bbox[2]
            middle = _middle_y(marker.bbox)
            if -1.0 <= gap <= 2.5 * line.size and line.bbox[1] - 1 <= middle <= line.bbox[3] + 1:
                line.marker = marker
                line.item = True
                used.add(marker.index)
                break
    return used


def _text_blocks(
    number: int, lines: list[_Line], body: float, reasons: list[str], borderline: set[str]
) -> list[Block]:
    # Lines join the block just above them when they share its size and column and follow it
    # closely; a list item and a formula always start their own block
    groups: list[list[_Line]] = []
    kinds: list[str] = []
    for line in lines:
        kind = _line_kind(line, reasons)
        target = None
        if not line.item and kind != "formula":
            candidates = [
                (index, group)
                for index, group in enumerate(groups)
                if kinds[index] != "formula" and _continues(group, line)
            ]
            if candidates:
                target = min(candidates, key=lambda pair: pair[1][-1].bbox[1] - line.bbox[3])[0]
        if target is None:
            groups.append([line])
            kinds.append("item" if line.item else kind)
        else:
            groups[target].append(line)
    blocks: list[Block] = []
    counts: Counter[str] = Counter()
    for group, kind in zip(groups, kinds, strict=True):
        pieces = [piece for line in group for piece in line.pieces]
        if any(line.marker is not None for line in group):
            pieces.extend(line.marker for line in group if line.marker is not None)
        size = max(line.size for line in group)
        text = "\n".join(" ".join(word.text for word in line.words) for line in group).strip()
        role: Role = "paragraph"
        if kind == "item":
            role = "list_item"
        elif kind == "formula":
            role = "formula"
        elif (
            size >= HEADING_RATIO * body
            and len(text.split()) <= HEADING_MAX_WORDS
            and len(group) <= 3
            and (not _from_ocr(group) or _has_words(text))
        ):
            # A heading OCR read from a scan has real words: large handwriting it reads is not
            role = "heading"
        borderline_heading = (
            role == "paragraph"
            and size >= BORDERLINE_RATIO * body
            and len(text.split()) <= HEADING_MAX_WORDS
            and len(group) <= 2
        )
        counts[role] += 1
        if borderline_heading:
            borderline.add(f"p{number}-{ID_PREFIX[role]}{counts[role]}")
        blocks.append(
            Block(
                id=f"p{number}-{ID_PREFIX[role]}{counts[role]}",
                role=role,
                pieces=sorted(piece.index for piece in pieces),
                bbox=_union([piece.bbox for piece in pieces]),
                text=text,
                font_size=size,
                stored=min(piece.index for piece in pieces),
            )
        )
    return blocks


def _scan_page(pieces: list[Piece], area: float) -> bool:
    # A picture covers the page and all the text on it is an invisible OCR layer
    text = [piece for piece in pieces if piece.kind == "text"]
    covered = any(
        piece.kind == "image" and piece.bbox is not None and _area(piece.bbox) >= SCAN_SHARE * area
        for piece in pieces
    )
    return covered and bool(text) and all(piece.invisible for piece in text)


def _from_ocr(group: list[_Line]) -> bool:
    return all(piece.invisible for line in group for piece in line.pieces)


def _has_words(text: str) -> bool:
    # At least one word of three letters, and most of the text letters
    letters = sum(character.isalpha() for character in text)
    return bool(re.search(r"[A-Za-z]{3}", text)) and letters >= 0.6 * len(text.replace(" ", ""))


def _line_kind(line: _Line, reasons: list[str]) -> str:
    glyphs = sum(piece.glyphs for piece in line.pieces)
    if line.math_share >= FORMULA_SHARE and glyphs >= 3:
        return "formula"
    # A centred line with math in it is displayed math, even where its words are upright
    if line.centred and line.math_share >= CENTRED_FORMULA_SHARE and glyphs >= 3:
        return "formula"
    if line.math_share >= FORMULA_UNSURE_SHARE and glyphs >= 3:
        reasons.append("formula")
    return "text"


def _join_formula_parts(blocks: list[Block]) -> list[Block]:
    # A big operator, its limits and the lines of a displayed equation are drawn apart; short
    # bits right beside a formula belong to it
    joined = True
    while joined:
        joined = False
        for formula in [block for block in blocks if block.role == "formula"]:
            for other in blocks:
                if other is formula or other.role not in {"formula", "paragraph"}:
                    continue
                if other.role == "paragraph" and len(other.text.split()) > 3:
                    continue
                size = max(formula.font_size, other.font_size, 1.0)
                if not _touch(formula.bbox, other.bbox, 0.8 * size):
                    continue
                formula.pieces = sorted(formula.pieces + other.pieces)
                formula.bbox = _union([formula.bbox, other.bbox])
                ordered = sorted(
                    [formula, other], key=lambda block: (-block.bbox[3], block.bbox[0])
                )
                formula.text = " ".join(block.text for block in ordered)
                formula.stored = min(formula.stored, other.stored)
                blocks.remove(other)
                joined = True
                break
            if joined:
                break
    return blocks


def _continues(group: list[_Line], line: _Line) -> bool:
    last = group[-1]
    size = max(last.size, line.size)
    if max(last.size, line.size) / max(min(last.size, line.size), 0.1) > 1.15:
        return False
    gap = last.bbox[1] - line.bbox[3]
    if gap < -0.5 * size or gap > 0.9 * size:
        return False
    box = _union([item.bbox for item in group])
    return line.bbox[0] < box[2] and box[0] < line.bbox[2]


def _slide_title(blocks: list[Block], page: PageContent, body: float, slides: bool) -> str | None:
    # On a slide, the top text block in the title band, a little larger than the body, is the
    # slide's title even when it is not much larger
    height = page.page_box[3] - page.page_box[1]
    text_blocks = [block for block in blocks if block.role in {"heading", "paragraph"}]
    if not text_blocks:
        return None
    top = max(text_blocks, key=lambda block: block.bbox[3])
    in_band = page.page_box[3] - top.bbox[3] < 0.25 * height
    if top.role == "heading" and in_band:
        return top.id
    if (
        slides
        and in_band
        and top.font_size >= BORDERLINE_RATIO * body
        and len(top.text.split()) <= HEADING_MAX_WORDS
    ):
        top.role = "heading"
        return top.id
    return None


def _promote_labels(blocks: list[Block], borderline: set[str]) -> set[str]:
    # A short line set a little larger right above smaller text, as a block's title or a
    # labelled definition is, heads that text
    promoted: set[str] = set()
    for block in blocks:
        if block.id not in borderline or len(block.text.split()) > 6:
            continue
        below = [
            other
            for other in blocks
            if other is not block
            and other.role in {"paragraph", "list_item", "formula"}
            and other.font_size < block.font_size
            and 0 <= block.bbox[1] - other.bbox[3] < 1.5 * block.font_size
            and other.bbox[0] < block.bbox[2]
            and block.bbox[0] < other.bbox[2]
        ]
        if below:
            block.role = "heading"
            promoted.add(block.id)
    return promoted


def _mark_lists(number: int, blocks: list[Block]) -> None:
    # Items stacked one under another form one list; deeper indents nest
    items = sorted(
        (block for block in blocks if block.role == "list_item"), key=lambda b: -b.bbox[3]
    )
    lists: list[list[Block]] = []
    for item in items:
        if lists and _same_list(lists[-1], item):
            lists[-1].append(item)
        else:
            lists.append([item])
    for index, members in enumerate(lists, start=1):
        indents = sorted({round(member.bbox[0] / 4) for member in members})
        for member in members:
            member.list_id = f"p{number}-l{index}"
            member.level = indents.index(round(member.bbox[0] / 4)) + 1


def _same_list(members: list[Block], item: Block) -> bool:
    last = members[-1]
    gap = last.bbox[1] - item.bbox[3]
    size = max(last.font_size, item.font_size, 1.0)
    return gap <= 2.5 * size and item.bbox[0] >= min(m.bbox[0] for m in members) - 2 * size


def _reading_order(
    blocks: list[Block], page: PageContent, title_id: str | None
) -> tuple[list[Block], str]:
    if not blocks:
        return [], "keep"
    top = page.page_box[3]
    left = page.page_box[0]
    units = [
        Unit(
            id=block.id,
            bbox=(
                block.bbox[0] - left,
                top - block.bbox[3],
                block.bbox[2] - left,
                top - block.bbox[1],
            ),
            stored=block.stored,
        )
        for block in blocks
    ]
    plan = plan_reading_order(units, first=title_id)
    by_id = {block.id: block for block in blocks}
    return [by_id[block_id] for block_id in plan.order], plan.decision


def _assign_heading_levels(pages: list[PageLayout]) -> None:
    # Larger headings are higher levels, across the whole document, with no level skipped
    sizes = sorted(
        {
            round(block.font_size * 2) / 2
            for page in pages
            for block in page.blocks
            if block.role == "heading"
        },
        reverse=True,
    )
    levels = {size: min(rank + 1, 6) for rank, size in enumerate(sizes)}
    # A heading is at most one level below the one before it, so no level is skipped
    previous = 0
    for page in pages:
        for block in page.blocks:
            if block.role == "heading":
                block.level = min(levels[round(block.font_size * 2) / 2], previous + 1)
                previous = block.level


def _merge_figures(seeds: list[list[Piece]]) -> list[list[Piece]]:
    # Pictures and drawings that overlap are one figure
    groups = [list(seed) for seed in seeds]
    merged = True
    while merged:
        merged = False
        for first in range(len(groups)):
            for second in range(first + 1, len(groups)):
                if _touch(
                    _union([p.bbox for p in groups[first]]),
                    _union([p.bbox for p in groups[second]]),
                    FIGURE_JOIN_GAP,
                ):
                    groups[first].extend(groups.pop(second))
                    merged = True
                    break
            if merged:
                break
    return groups


def _figure_holding(piece: Piece, figures: list[list[Piece]], body: float) -> int | None:
    # Text is drawn on a figure when it sits on or right beside one of the figure's own
    # pictures or drawings; a heading near a group of pictures is not one of their labels
    if piece.font_size >= HEADING_RATIO * body:
        return None
    x, y = (piece.bbox[0] + piece.bbox[2]) / 2, _middle_y(piece.bbox)
    for index, figure in enumerate(figures):
        if not _contains(_union([member.bbox for member in figure]), x, y, 0.0):
            continue
        if any(_contains(member.bbox, x, y, body) for member in figure):
            return index
    return None


def _only_rules(cluster: list[Piece]) -> bool:
    return all(min(p.bbox[2] - p.bbox[0], p.bbox[3] - p.bbox[1]) < 2.5 for p in cluster)


def _is_ruled_grid(cluster: list[Piece]) -> bool:
    boxes = [piece.bbox for piece in cluster]
    across = sum(box[2] - box[0] > box[3] - box[1] for box in boxes)
    down = len(boxes) - across
    # A frame around something is two lines each way; a grid has lines inside it too
    return across >= 1 and down >= 1 and max(across, down) >= 3


def _is_frame(cluster: list[Piece], box: Bbox, text: list[Piece]) -> bool:
    # One painted shape fills most of the drawing and text sits inside it
    largest = max(_area(piece.bbox) for piece in cluster)
    if largest < 0.7 * _area(box):
        return False
    return any(
        _contains(box, (piece.bbox[0] + piece.bbox[2]) / 2, _middle_y(piece.bbox), 0.0)
        for piece in text
    )


def _holds_label(box: Bbox, labels: list[Piece]) -> bool:
    return any(
        _contains(box, (label.bbox[0] + label.bbox[2]) / 2, _middle_y(label.bbox), 0.0)
        and _area(label.bbox) < 0.5 * _area(box)
        for label in labels
    )


def _clusters(pieces: list[Piece], gap: float) -> list[list[Piece]]:
    parent = list(range(len(pieces)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    for first in range(len(pieces)):
        for second in range(first + 1, len(pieces)):
            if _touch(pieces[first].bbox, pieces[second].bbox, gap):
                parent[find(first)] = find(second)
    groups: dict[int, list[Piece]] = {}
    for index, piece in enumerate(pieces):
        groups.setdefault(find(index), []).append(piece)
    return list(groups.values())


def _touch(first: Bbox, second: Bbox, gap: float) -> bool:
    return not (
        first[2] + gap < second[0]
        or second[2] + gap < first[0]
        or first[3] + gap < second[1]
        or second[3] + gap < first[1]
    )


def _contains(box: Bbox, x: float, y: float, slack: float) -> bool:
    return box[0] - slack <= x <= box[2] + slack and box[1] - slack <= y <= box[3] + slack


def _union(boxes: list[Bbox]) -> Bbox:
    return (
        min(box[0] for box in boxes),
        min(box[1] for box in boxes),
        max(box[2] for box in boxes),
        max(box[3] for box in boxes),
    )


def _area(box: Bbox) -> float:
    return max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])


def _middle_y(box: Bbox) -> float:
    return (box[1] + box[3]) / 2


def _squarish(box: Bbox) -> bool:
    width, height = box[2] - box[0], box[3] - box[1]
    return max(width, height) <= 3 * max(min(width, height), 0.5)


def _grid(value: float) -> int:
    return round(value / 4)


def _unique(values) -> list[str]:
    seen: list[str] = []
    for value in values:
        if value not in seen:
            seen.append(value)
    return seen
