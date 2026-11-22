from dataclasses import dataclass, field, replace
from typing import Any, Literal

import pikepdf

# Where every piece of a PDF page is drawn. A PDF page is a list of drawing instructions, not a
# document: nothing in it says "heading" or "picture of a graph". This walks the instructions,
# keeps the graphics and text state the way a viewer does, and records each drawn piece with
# its box, so the layout can be read from where things sit and later marked without changing
# a single instruction. Boxes are in PDF points with the page's own bottom-left origin.

Bbox = tuple[float, float, float, float]
Matrix = tuple[float, float, float, float, float, float]
PieceKind = Literal["text", "image", "path", "form", "shading"]

IDENTITY: Matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
PAINT_OPERATORS = {"S", "s", "f", "F", "f*", "B", "B*", "b", "b*"}
PATH_OPERATORS = {"m", "l", "c", "v", "y", "h", "re"}
SHOW_OPERATORS = {"Tj", "TJ", "'", '"'}
# A glyph's box, as a share of the font size, below and above the baseline
DESCENT = -0.22
ASCENT = 0.78
# Forms inside forms deeper than this are drawn but not looked into
MAX_FORM_DEPTH = 8
# Text drawn with this rendering mode is invisible, as in the hidden text layer of a scan
INVISIBLE_TEXT = 3


@dataclass(frozen=True)
class Piece:
    # One drawn thing, in drawing order: a run of text shown by one instruction, a picture, a
    # painted path, a shading, or a form drawn as a whole
    index: int
    kind: PieceKind
    start: int
    end: int
    bbox: Bbox | None
    font_size: float = 0.0
    font_name: str = ""
    glyphs: int = 0
    in_text_object: bool = False
    invisible: bool = False
    form_has_text: bool = False
    # The innermost marked content the piece is drawn in, as the PDF's tag and identifier
    tag: str | None = None
    mcid: int | None = None
    # For text shown by TJ, where each of its strings is drawn: (position in the array, left,
    # right), so a run that spans table cells can be split between them
    spans: tuple[tuple[int, float, float], ...] = ()


@dataclass(frozen=True)
class PageContent:
    pieces: list[Piece]
    page_box: Bbox
    rotation: int


def read_page(page: pikepdf.Page) -> PageContent:
    # Every drawn piece of one page, from its content stream
    resources = page.obj.get("/Resources", pikepdf.Dictionary())
    instructions = list(pikepdf.parse_content_stream(page))
    walker = _Walker(resources, top_level=True)
    walker.walk(instructions, _State(), [])
    box = page.mediabox
    rotation = int(page.obj.get("/Rotate", 0)) % 360
    return PageContent(
        pieces=walker.pieces,
        page_box=(float(box[0]), float(box[1]), float(box[2]), float(box[3])),
        rotation=rotation,
    )


def multiply(first: Matrix, second: Matrix) -> Matrix:
    a, b, c, d, e, f = first
    g, h, i, j, k, m = second
    return (
        a * g + b * i,
        a * h + b * j,
        c * g + d * i,
        c * h + d * j,
        e * g + f * i + k,
        e * h + f * j + m,
    )


def transform(matrix: Matrix, x: float, y: float) -> tuple[float, float]:
    return (
        matrix[0] * x + matrix[2] * y + matrix[4],
        matrix[1] * x + matrix[3] * y + matrix[5],
    )


def bounds(points: list[tuple[float, float]]) -> Bbox | None:
    if not points:
        return None
    xs = [point[0] for point in points]
    ys = [point[1] for point in points]
    return (min(xs), min(ys), max(xs), max(ys))


def _numbers(operands: Any) -> list[float]:
    return [float(value) for value in operands]


class _Font:
    # Glyph widths, which decide how far each glyph moves the text position
    def __init__(self, font: Any) -> None:
        subtype = str(font.get("/Subtype", ""))
        # The font's own name without the subset prefix, as in CMMI10 from ABCDEF+CMMI10
        self.name = str(font.get("/BaseFont", "")).lstrip("/").split("+")[-1]
        self.two_byte = subtype == "/Type0"
        self.widths: dict[int, float] = {}
        self.default = 0.5
        if self.two_byte:
            self._cid_widths(font)
            return
        first = int(font.get("/FirstChar", 0))
        scale = 0.001
        if subtype == "/Type3":
            matrix = font.get("/FontMatrix")
            scale = float(matrix[0]) if matrix is not None else 0.001
        for offset, width in enumerate(font.get("/Widths", [])):
            self.widths[first + offset] = float(width) * scale
        descriptor = font.get("/FontDescriptor")
        if descriptor is not None and "/MissingWidth" in descriptor:
            self.default = float(descriptor.MissingWidth) * scale

    def _cid_widths(self, font: Any) -> None:
        descendants = font.get("/DescendantFonts")
        if not descendants:
            return
        descendant = descendants[0]
        self.default = float(descendant.get("/DW", 1000)) / 1000
        items = list(descendant.get("/W", []))
        position = 0
        while position + 1 < len(items):
            first = int(items[position])
            following = items[position + 1]
            if isinstance(following, pikepdf.Array):
                for offset, width in enumerate(following):
                    self.widths[first + offset] = float(width) / 1000
                position += 2
            elif position + 2 < len(items):
                for code in range(first, int(following) + 1):
                    self.widths[code] = float(items[position + 2]) / 1000
                position += 3
            else:
                break

    def codes(self, data: bytes) -> list[int]:
        if self.two_byte:
            return [int.from_bytes(data[at : at + 2], "big") for at in range(0, len(data) - 1, 2)]
        return list(data)

    def width(self, code: int) -> float:
        return self.widths.get(code, self.default)


@dataclass
class _State:
    ctm: Matrix = IDENTITY
    font: _Font | None = None
    size: float = 0.0
    char_space: float = 0.0
    word_space: float = 0.0
    horizontal: float = 1.0
    leading: float = 0.0
    rise: float = 0.0
    render_mode: int = 0

    def copy(self) -> "_State":
        return replace(self)


@dataclass
class _Text:
    # The text object being drawn: its matrices and the instruction that opened it
    matrix: Matrix = IDENTITY
    line: Matrix = IDENTITY
    open: bool = False


@dataclass
class _Walker:
    resources: Any
    top_level: bool
    pieces: list[Piece] = field(default_factory=list)
    points: list[tuple[float, float]] = field(default_factory=list)
    has_text: bool = False
    depth: int = 0
    fonts: dict[str, _Font | None] = field(default_factory=dict)

    def walk(self, instructions: list[Any], state: _State, marks: list[tuple[str, int | None]]):
        saved: list[_State] = []
        text = _Text()
        path: list[tuple[float, float]] = []
        path_start: int | None = None
        for index, instruction in enumerate(instructions):
            operator = str(instruction.operator)
            operands = instruction.operands
            if operator == "q":
                saved.append(state.copy())
            elif operator == "Q":
                if saved:
                    state = saved.pop()
            elif operator == "cm":
                state.ctm = multiply(tuple(_numbers(operands)), state.ctm)  # type: ignore[arg-type]
            elif operator in {"BDC", "BMC"}:
                marks.append(_mark(operator, operands))
            elif operator == "EMC":
                if marks:
                    marks.pop()
            elif operator == "BT":
                text = _Text(open=True)
            elif operator == "ET":
                text = _Text()
            elif operator in SHOW_OPERATORS:
                text = self._show(index, operator, operands, state, text, marks)
            elif operator in PATH_OPERATORS:
                path_start = index if path_start is None else path_start
                path.extend(_path_points(operator, operands, state.ctm))
            elif operator in PAINT_OPERATORS or operator == "n":
                if operator != "n" and path:
                    start = path_start if path_start is not None else index
                    self._add("path", start, index, path, marks, text.open)
                path, path_start = [], None
            elif operator == "sh":
                self._add("shading", index, index, [], marks, text.open)
            elif operator == "INLINE IMAGE":
                self._add("image", index, index, _unit_square(state.ctm), marks, text.open)
            elif operator == "Do":
                self._draw_object(index, operands, state, marks, text.open)
            else:
                self._text_state(operator, operands, state, text)

    def _text_state(self, operator: str, operands: Any, state: _State, text: _Text) -> None:
        if operator == "Tf":
            state.font = self._font(str(operands[0]))
            state.size = float(operands[1])
        elif operator == "Tc":
            state.char_space = float(operands[0])
        elif operator == "Tw":
            state.word_space = float(operands[0])
        elif operator == "Tz":
            state.horizontal = float(operands[0]) / 100
        elif operator == "TL":
            state.leading = float(operands[0])
        elif operator == "Ts":
            state.rise = float(operands[0])
        elif operator == "Tr":
            state.render_mode = int(operands[0])
        elif operator == "Tm":
            text.matrix = text.line = tuple(_numbers(operands))  # type: ignore[assignment]
        elif operator in {"Td", "TD"}:
            x, y = _numbers(operands)
            if operator == "TD":
                state.leading = -y
            text.matrix = text.line = multiply((1, 0, 0, 1, x, y), text.line)
        elif operator == "T*":
            text.matrix = text.line = multiply((1, 0, 0, 1, 0, -state.leading), text.line)

    def _show(
        self,
        index: int,
        operator: str,
        operands: Any,
        state: _State,
        text: _Text,
        marks: list[tuple[str, int | None]],
    ) -> _Text:
        # Move through each glyph as a viewer does and keep the corners of every glyph box
        if operator in {"'", '"'}:
            if operator == '"':
                state.word_space, state.char_space = float(operands[0]), float(operands[1])
            text.matrix = text.line = multiply((1, 0, 0, 1, 0, -state.leading), text.line)
        items = operands[-1]
        parts = list(items) if isinstance(items, pikepdf.Array) else [items]
        points: list[tuple[float, float]] = []
        spans: list[tuple[int, float, float]] = []
        glyphs = 0
        font = state.font
        scale = state.size * state.horizontal
        for position, part in enumerate(parts):
            if not isinstance(part, pikepdf.String):
                text.matrix = multiply((1, 0, 0, 1, -float(part) / 1000 * scale, 0), text.matrix)
                continue
            if font is None:
                continue
            drawn = len(points)
            for code in font.codes(bytes(part)):
                rendering = multiply(
                    (scale, 0, 0, state.size, 0, state.rise), multiply(text.matrix, state.ctm)
                )
                width = font.width(code)
                points.extend(
                    transform(rendering, x, y) for x in (0.0, width) for y in (DESCENT, ASCENT)
                )
                space = state.word_space if not font.two_byte and code == 32 else 0.0
                advance = (width * state.size + state.char_space + space) * state.horizontal
                text.matrix = multiply((1, 0, 0, 1, advance, 0), text.matrix)
                glyphs += 1
            if operator == "TJ" and len(points) > drawn:
                xs = [x for x, _ in points[drawn:]]
                spans.append((position, min(xs), max(xs)))
        if not points:
            return text
        rendering = multiply(text.matrix, state.ctm)
        size = abs(state.size) * (abs(rendering[3]) or abs(rendering[1]) or 1.0)
        self.has_text = True
        self._add(
            "text",
            index,
            index,
            points,
            marks,
            True,
            font_size=size,
            font_name=font.name if font is not None else "",
            glyphs=glyphs,
            invisible=state.render_mode == INVISIBLE_TEXT,
            spans=tuple(spans),
        )
        return text

    def _draw_object(
        self,
        index: int,
        operands: Any,
        state: _State,
        marks: list[tuple[str, int | None]],
        in_text: bool,
    ) -> None:
        xobject = self.resources.get("/XObject", {}).get(str(operands[0]))
        if xobject is None:
            return
        subtype = str(xobject.get("/Subtype", ""))
        if subtype == "/Image":
            self._add("image", index, index, _unit_square(state.ctm), marks, in_text)
            return
        if subtype != "/Form":
            return
        matrix = tuple(_numbers(xobject.get("/Matrix", IDENTITY)))
        inner = state.copy()
        inner.ctm = multiply(matrix, state.ctm)  # type: ignore[arg-type]
        form = _Walker(
            xobject.get("/Resources", self.resources),
            top_level=False,
            depth=self.depth + 1,
        )
        if self.depth < MAX_FORM_DEPTH:
            form.walk(list(pikepdf.parse_content_stream(xobject)), inner, list(marks))
        points = form.points
        frame = xobject.get("/BBox")
        if frame is not None:
            # A form draws nothing outside its own box
            x0, y0, x1, y1 = _numbers(frame)
            limit = bounds([transform(inner.ctm, x, y) for x in (x0, x1) for y in (y0, y1)])
            drawn = bounds(points)
            if limit is not None and drawn is not None:
                clipped = (
                    max(drawn[0], limit[0]),
                    max(drawn[1], limit[1]),
                    min(drawn[2], limit[2]),
                    min(drawn[3], limit[3]),
                )
                points = (
                    [(clipped[0], clipped[1]), (clipped[2], clipped[3])]
                    if clipped[0] <= clipped[2] and clipped[1] <= clipped[3]
                    else []
                )
        self.has_text = self.has_text or form.has_text
        self._add("form", index, index, points, marks, in_text, form_has_text=form.has_text)

    def _font(self, name: str) -> _Font | None:
        if name not in self.fonts:
            font = self.resources.get("/Font", {}).get(name)
            self.fonts[name] = _Font(font) if font is not None else None
        return self.fonts[name]

    def _add(
        self,
        kind: PieceKind,
        start: int,
        end: int,
        points: list[tuple[float, float]],
        marks: list[tuple[str, int | None]],
        in_text: bool,
        **details: Any,
    ) -> None:
        self.points.extend(points)
        if not self.top_level:
            return
        tag, mcid = _innermost(marks)
        self.pieces.append(
            Piece(
                index=len(self.pieces),
                kind=kind,
                start=start,
                end=end,
                bbox=bounds(points),
                in_text_object=in_text,
                tag=tag,
                mcid=mcid,
                **details,
            )
        )


def _mark(operator: str, operands: Any) -> tuple[str, int | None]:
    tag = str(operands[0]) if operands else ""
    mcid = None
    if operator == "BDC" and len(operands) > 1 and isinstance(operands[1], pikepdf.Dictionary):
        value = operands[1].get("/MCID")
        mcid = int(value) if value is not None else None
    return tag, mcid


def _innermost(marks: list[tuple[str, int | None]]) -> tuple[str | None, int | None]:
    # The nearest enclosing identifier, and the innermost tag
    for tag, mcid in reversed(marks):
        if mcid is not None:
            return tag, mcid
    return (marks[-1][0], None) if marks else (None, None)


def _unit_square(matrix: Matrix) -> list[tuple[float, float]]:
    # A picture fills the unit square of the current transformation
    return [transform(matrix, x, y) for x in (0.0, 1.0) for y in (0.0, 1.0)]


def _path_points(operator: str, operands: Any, matrix: Matrix) -> list[tuple[float, float]]:
    values = _numbers(operands)
    if operator == "re":
        x, y, width, height = values
        corners = [(x, y), (x + width, y), (x, y + height), (x + width, y + height)]
    else:
        corners = list(zip(values[0::2], values[1::2], strict=False))
    return [transform(matrix, x, y) for x, y in corners]
