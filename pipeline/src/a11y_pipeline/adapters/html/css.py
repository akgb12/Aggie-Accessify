import colorsys
import re
from dataclasses import dataclass, field

from PIL import ImageColor

from a11y_pipeline.adapters.html.source import Node, Page, start_tag_attributes

# Enough of CSS to know the colour of each piece of text on a page and what is behind it, from
# the page's own <style> blocks, style attributes and the old colour attributes, with what a
# browser does when nothing is set. Each colour remembers where it was written, so a colour too
# faint to read is changed there and nowhere else. Where the answer depends on something this
# does not follow (a background picture, a variable, a selector it cannot match), the colour is
# unknown, and nothing is changed on a guess.

RGB = tuple[int, int, int]
BLACK: RGB = (0, 0, 0)
WHITE: RGB = (255, 255, 255)
LINK_BLUE: RGB = (0, 0, 238)
BASE_PX = 16.0
COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
# Pseudo-classes that hold only while someone points at, focuses or has visited an element
STATE = {
    "hover", "focus", "active", "visited", "focus-within", "focus-visible", "target",
    "checked", "disabled", "enabled", "invalid", "valid", "placeholder-shown", "autofill",
    "indeterminate", "default", "required", "optional", "read-only", "read-write",
}  # fmt: skip
# Pseudo-classes worked out from the page itself
FOLLOWED = {
    "link", "root", "first-child", "last-child", "only-child", "first-of-type", "last-of-type",
    "only-of-type", "nth-child", "nth-of-type", "nth-last-child", "nth-last-of-type", "not",
}  # fmt: skip
KEYWORD_SIZES = {
    "xx-small": 9.0, "x-small": 10.0, "small": 13.0, "medium": 16.0, "large": 18.0,
    "x-large": 24.0, "xx-large": 32.0, "xxx-large": 48.0,
}  # fmt: skip
# How large a browser shows these, relative to the text around them
SCALED = {"h1": 2.0, "h2": 1.5, "h3": 1.17, "h4": 1.0, "h5": 0.83, "h6": 0.67, "small": 0.83,
          "big": 1.2, "sub": 0.83, "sup": 0.83}  # fmt: skip
BOLD_TAGS = {"b", "strong", "th", "h1", "h2", "h3", "h4", "h5", "h6"}
# <font size="1"> to "7"
FONT_SIZES = {1: 10.0, 2: 13.0, 3: 16.0, 4: 18.0, 5: 24.0, 6: 32.0, 7: 48.0}
HIDDEN_TAGS = {"head", "script", "style", "template", "noscript", "title", "meta", "link"}


@dataclass(frozen=True)
class Declaration:
    name: str
    value: str
    important: bool
    # Where the value stands in the page, so it can be changed in place; -1 when it cannot
    start: int
    end: int
    # "style" for a <style> block, "inline" for a style attribute, "attribute" for an old one
    origin: str


@dataclass(frozen=True)
class Selector:
    # Compound parts from right to left, each with the combinator to the next part leftwards
    parts: list[tuple[dict, str]]
    specificity: tuple[int, int, int]
    # A pseudo-class this does not follow is in it, so whether it matches is not known
    unsure: bool


@dataclass(frozen=True)
class Rule:
    selectors: list[Selector]
    declarations: list[Declaration]
    order: int


@dataclass
class Style:
    colour: tuple[float, float, float, float] | None
    colour_from: Declaration | None
    background: RGB | None
    background_from: Declaration | None
    font_px: float | None
    bold: bool
    hidden: bool
    # Why the colour or background is not known, when it is not
    unknown: str = ""


@dataclass
class Sheet:
    rules: list[Rule] = field(default_factory=list)


def read_sheet(page: Page) -> Sheet:
    sheet = Sheet()
    for node in page.nodes:
        if node.tag != "style" or node.end is None:
            continue
        media = node.attrs.get("media", "").lower()
        if media and not _screen(media):
            continue
        text = page.source[node.start_end : node.end]
        _read_rules(text, node.start_end, sheet)
    return sheet


def _screen(media: str) -> bool:
    return any(word in media for word in ("all", "screen")) or not media.strip()


def _read_rules(text: str, base: int, sheet: Sheet) -> None:
    # Comments, and the "<!--" and "-->" old pages wrap their styles in, become spaces, so every
    # position still points at the same character
    text = COMMENT.sub(lambda match: " " * len(match.group(0)), text)
    text = text.replace("<!--", "    ").replace("-->", "   ")
    at = 0
    while at < len(text):
        open_brace = text.find("{", at)
        if open_brace < 0:
            return
        prelude = text[at:open_brace].strip()
        close = _matching(text, open_brace)
        body_start, body_end = open_brace + 1, close
        if prelude.startswith("@"):
            word = prelude[1:].split(None, 1)
            name = word[0].lower() if word else ""
            if name in {"media", "supports", "layer", "container"}:
                condition = word[1].lower() if len(word) > 1 else ""
                if name != "media" or _screen_query(condition):
                    _read_rules(text[body_start:body_end], base + body_start, sheet)
        elif prelude:
            selectors = [_selector(part) for part in _split_commas(prelude)]
            declarations = _declarations(text[body_start:body_end], base + body_start, "style")
            if all(selector is not None for selector in selectors):
                sheet.rules.append(
                    Rule(
                        selectors=[s for s in selectors if s is not None],
                        declarations=declarations,
                        order=len(sheet.rules),
                    )
                )
        at = close + 1
    # An @import or @charset line ends at a semicolon; it brings nothing this follows


def _screen_query(condition: str) -> bool:
    # Rules for print, or only for narrow screens, are not what the page shows on a computer
    if "print" in condition and "screen" not in condition:
        return False
    return "max-width" not in condition and "prefers-color-scheme: dark" not in condition


def _matching(text: str, open_brace: int) -> int:
    depth = 0
    quote = ""
    for index in range(open_brace, len(text)):
        character = text[index]
        if quote:
            if character == quote and text[index - 1] != "\\":
                quote = ""
        elif character in "\"'":
            quote = character
        elif character == "{":
            depth += 1
        elif character == "}":
            depth -= 1
            if depth == 0:
                return index
    return len(text)


def _split_commas(text: str) -> list[str]:
    parts, depth, current = [], 0, ""
    for character in text:
        if character in "([":
            depth += 1
        elif character in ")]":
            depth -= 1
        if character == "," and depth == 0:
            parts.append(current)
            current = ""
        else:
            current += character
    parts.append(current)
    return [part.strip() for part in parts if part.strip()]


def _declarations(text: str, base: int, origin: str) -> list[Declaration]:
    found: list[Declaration] = []
    at = 0
    for part in _split_semicolons(text):
        start = text.index(part, at)
        at = start + len(part)
        if ":" not in part:
            continue
        name, value = part.split(":", 1)
        value_start = start + len(name) + 1
        stripped = value.strip()
        important = bool(re.search(r"!\s*important\s*$", stripped, re.IGNORECASE))
        if important:
            stripped = re.sub(r"\s*!\s*important\s*$", "", stripped, flags=re.IGNORECASE)
        offset = value_start + (len(value) - len(value.lstrip()))
        found.append(
            Declaration(
                name=name.strip().lower(),
                value=stripped,
                important=important,
                start=base + offset,
                end=base + offset + len(stripped),
                origin=origin,
            )
        )
    return found


def _split_semicolons(text: str) -> list[str]:
    parts, depth, current, quote = [], 0, "", ""
    for character in text:
        if quote:
            if character == quote:
                quote = ""
        elif character in "\"'":
            quote = character
        elif character == "(":
            depth += 1
        elif character == ")":
            depth -= 1
        elif character == ";" and depth == 0:
            parts.append(current)
            current = ""
            continue
        current += character
    parts.append(current)
    return [part for part in parts if part.strip()]


COMPOUND = re.compile(
    r"""(?P<tag>\*|[a-zA-Z][\w-]*)|\#(?P<id>[\w-]+)|\.(?P<cls>[\w-]+)"""
    r"""|\[(?P<attr>[^\]]+)\]|::?(?P<pseudo>[\w-]+)(?:\((?P<arg>[^)]*)\))?"""
)


def _selector(text: str) -> Selector | None:
    # None for a selector that never matches what is shown, such as ::before or a:hover
    tokens = _selector_tokens(text.strip())
    parts: list[tuple[dict, str]] = []
    combinator = " "
    ids = classes = tags = 0
    unsure = False
    pending: list[tuple[dict, str]] = []
    for token in tokens:
        if token is None or token == "":
            continue
        if token in {">", "+", "~"}:
            combinator = token
            continue
        compound: dict = {"tag": None, "id": None, "classes": [], "attrs": [], "pseudo": []}
        at = 0
        for match in COMPOUND.finditer(token):
            if match.start() != at:
                return Selector(parts=[], specificity=(0, 0, 0), unsure=True)
            at = match.end()
            if match.group("tag"):
                compound["tag"] = match.group("tag").lower()
                tags += match.group("tag") != "*"
            elif match.group("id"):
                compound["id"] = match.group("id")
                ids += 1
            elif match.group("cls"):
                compound["classes"].append(match.group("cls"))
                classes += 1
            elif match.group("attr"):
                compound["attrs"].append(match.group("attr"))
                classes += 1
            else:
                pseudo = match.group("pseudo").lower()
                if match.group(0).startswith("::") or pseudo in {
                    "before",
                    "after",
                    "selection",
                    "placeholder",
                    "marker",
                    "first-line",
                    "first-letter",
                }:
                    return None
                if pseudo in STATE:
                    return None
                if pseudo not in FOLLOWED:
                    unsure = True
                compound["pseudo"].append((pseudo, (match.group("arg") or "").strip()))
                classes += 1
        if at != len(token):
            return Selector(parts=[], specificity=(0, 0, 0), unsure=True)
        pending.append((compound, combinator))
        combinator = " "
    # Right to left, each part with the combinator that joins it to the part on its left
    for index in range(len(pending) - 1, -1, -1):
        parts.append((pending[index][0], pending[index][1] if index else ""))
    return Selector(parts=parts, specificity=(ids, classes, tags), unsure=unsure)


def _selector_tokens(text: str) -> list[str]:
    # Compounds and the combinators between them; "+" inside nth-child(2n+1) is not one
    tokens: list[str] = []
    current = ""
    depth = 0
    for character in text:
        if character in "([":
            depth += 1
        elif character in ")]":
            depth -= 1
        if depth == 0 and (character.isspace() or character in ">+~"):
            if current:
                tokens.append(current)
                current = ""
            if character in ">+~":
                tokens.append(character)
            continue
        current += character
    if current:
        tokens.append(current)
    return tokens


def matches(selector: Selector, node: Node) -> bool | None:
    # True or False, or None when a part this does not follow decides it
    if not selector.parts:
        return None
    result = _match_from(selector.parts, 0, node)
    if result and selector.unsure:
        return None
    return result


def _match_from(parts: list[tuple[dict, str]], index: int, node: Node) -> bool:
    compound, _ = parts[index]
    if not _compound(compound, node):
        return False
    if index + 1 == len(parts):
        return True
    combinator = parts[index][1] or " "
    if combinator == ">":
        return node.parent is not None and _match_from(parts, index + 1, node.parent)
    if combinator == " ":
        return any(
            _match_from(parts, index + 1, ancestor)
            for ancestor in node.ancestors()
            if ancestor.tag != "#document"
        )
    siblings = node.parent.elements() if node.parent is not None else []
    before = siblings[: siblings.index(node)] if node in siblings else []
    if combinator == "+":
        return bool(before) and _match_from(parts, index + 1, before[-1])
    return any(_match_from(parts, index + 1, sibling) for sibling in before)


def _compound(compound: dict, node: Node) -> bool:
    if node.tag == "#document":
        return False
    if compound["tag"] not in (None, "*") and compound["tag"] != node.tag:
        return False
    if compound["id"] is not None and node.attrs.get("id") != compound["id"]:
        return False
    names = node.attrs.get("class", "").split()
    if any(name not in names for name in compound["classes"]):
        return False
    for attribute in compound["attrs"]:
        if not _attribute(attribute, node):
            return False
    for pseudo, argument in compound["pseudo"]:
        if pseudo in FOLLOWED and not _pseudo(pseudo, argument, node):
            return False
    return True


def _pseudo(pseudo: str, argument: str, node: Node) -> bool:
    if pseudo == "link":
        return node.tag in {"a", "area"} and "href" in node.attrs
    if pseudo == "root":
        return node.tag == "html"
    if pseudo == "not":
        inner = _selector(argument)
        if inner is None or len(inner.parts) != 1 or inner.unsure:
            return True
        return not _compound(inner.parts[0][0], node)
    siblings = node.parent.elements() if node.parent is not None else [node]
    if pseudo.endswith("of-type"):
        siblings = [sibling for sibling in siblings if sibling.tag == node.tag]
    position = siblings.index(node) + 1
    if pseudo in {"first-child", "first-of-type"}:
        return position == 1
    if pseudo in {"last-child", "last-of-type"}:
        return position == len(siblings)
    if pseudo in {"only-child", "only-of-type"}:
        return len(siblings) == 1
    if pseudo in {"nth-child", "nth-of-type"}:
        return _nth(argument, position)
    if pseudo in {"nth-last-child", "nth-last-of-type"}:
        return _nth(argument, len(siblings) - position + 1)
    return False


def _nth(argument: str, position: int) -> bool:
    text = argument.replace(" ", "").lower()
    if text == "odd":
        return position % 2 == 1
    if text == "even":
        return position % 2 == 0
    match = re.fullmatch(r"([+-]?\d*)n([+-]\d+)?|([+-]?\d+)", text)
    if match is None:
        return False
    if match.group(3) is not None:
        return position == int(match.group(3))
    step_text = match.group(1)
    step = -1 if step_text == "-" else int(step_text) if step_text not in {"", "+"} else 1
    offset = int(match.group(2) or 0)
    if step == 0:
        return position == offset
    return (position - offset) % step == 0 and (position - offset) // step >= 0


def _attribute(text: str, node: Node) -> bool:
    match = re.match(r"""\s*([\w:-]+)\s*(?:([~|^$*]?=)\s*["']?([^"']*)["']?)?\s*(i)?\s*$""", text)
    if match is None:
        return False
    name, operator, expected = match.group(1).lower(), match.group(2), match.group(3) or ""
    if name not in node.attrs:
        return False
    value = node.attrs[name]
    if operator is None:
        return True
    if match.group(4):
        value, expected = value.lower(), expected.lower()
    return {
        "=": value == expected,
        "~=": expected in value.split(),
        "|=": value == expected or value.startswith(expected + "-"),
        "^=": value.startswith(expected),
        "$=": value.endswith(expected),
        "*=": expected in value,
    }[operator]


def parse_colour(value: str) -> tuple[float, float, float, float] | None:
    # Red, green, blue and opacity, or None for a colour that is not a plain colour
    text = value.strip().lower()
    if text == "transparent":
        return (0.0, 0.0, 0.0, 0.0)
    function = re.fullmatch(r"(rgba?|hsla?)\((.*)\)", text)
    if function is not None:
        numbers = re.split(r"[\s,/]+", function.group(2).strip())
        if len(numbers) not in {3, 4}:
            return None
        try:
            alpha = _channel(numbers[3], 1.0) if len(numbers) == 4 else 1.0
            if function.group(1).startswith("rgb"):
                red, green, blue = (_channel(number, 255.0) for number in numbers[:3])
            else:
                hue = float(numbers[0].removesuffix("deg")) / 360
                saturation = float(numbers[1].rstrip("%")) / 100
                lightness = float(numbers[2].rstrip("%")) / 100
                red, green, blue = (
                    part * 255 for part in colorsys.hls_to_rgb(hue % 1, lightness, saturation)
                )
        except ValueError:
            return None
        return (red, green, blue, max(0.0, min(1.0, alpha)))
    if not re.fullmatch(r"#[0-9a-f]{3,8}|[a-z]+", text):
        return None
    try:
        parsed = ImageColor.getrgb(text)
    except ValueError:
        return None
    alpha = parsed[3] / 255 if len(parsed) == 4 else 1.0
    return (float(parsed[0]), float(parsed[1]), float(parsed[2]), alpha)


def _channel(text: str, scale: float) -> float:
    if text.endswith("%"):
        return float(text[:-1]) / 100 * scale
    return float(text)


def blend(colour: tuple[float, float, float, float], under: RGB) -> RGB:
    alpha = colour[3]
    return tuple(  # type: ignore[return-value]
        round(colour[i] * alpha + under[i] * (1 - alpha)) for i in range(3)
    )


class Styles:
    # Each element's text colour, background, size and weight, worked out once
    def __init__(self, page: Page) -> None:
        self.page = page
        self.sheet = read_sheet(page)
        self._styles: dict[int, Style] = {}
        self._declared: dict[int, dict[str, tuple[Declaration | None, bool]]] = {}

    def declared(self, node: Node) -> dict[str, tuple[Declaration | None, bool]]:
        # Each property's winning declaration, and whether a rule this cannot match might
        # have set it instead
        if node.index in self._declared:
            return self._declared[node.index]
        ranked: list[tuple[tuple, Declaration]] = []
        unsure: list[tuple[tuple, str]] = []
        for _name, value in _presentational(self.page, node):
            ranked.append(((0, 0, (0, 0, 0), -1, 0), value))
        for rule in self.sheet.rules:
            for selector in rule.selectors:
                matched = matches(selector, node)
                if matched is False:
                    continue
                for position, declaration in enumerate(rule.declarations):
                    key = (declaration.important, 1, selector.specificity, rule.order, position)
                    if matched is None:
                        unsure.append((key, declaration.name))
                    else:
                        ranked.append((key, declaration))
        for position, declaration in enumerate(_inline(self.page, node)):
            ranked.append(((declaration.important, 2, (1, 0, 0), 0, position), declaration))
        ranked.sort(key=lambda item: item[0])
        keys: dict[str, tuple] = {}
        winners: dict[str, tuple[Declaration | None, bool]] = {}
        for key, declaration in ranked:
            for name in _longhands(declaration.name):
                winners[name] = (declaration, False)
                keys[name] = key
        # A rule this cannot match matters only where it would win if it did
        for key, name in unsure:
            for longhand in _longhands(name):
                if longhand not in keys or key > keys[longhand]:
                    winners[longhand] = (winners.get(longhand, (None, False))[0], True)
        self._declared[node.index] = winners
        return winners

    def style(self, node: Node) -> Style:
        if node.index in self._styles:
            return self._styles[node.index]
        parent = (
            self.style(node.parent)
            if node.parent is not None and node.parent.tag != "#document"
            else Style(
                colour=(*BLACK, 1.0),
                colour_from=None,
                background=WHITE,
                background_from=None,
                font_px=BASE_PX,
                bold=False,
                hidden=False,
            )
        )
        declared = self.declared(node)
        style = Style(
            colour=parent.colour,
            colour_from=parent.colour_from,
            background=parent.background,
            background_from=parent.background_from,
            font_px=parent.font_px,
            bold=parent.bold,
            hidden=parent.hidden,
            unknown=parent.unknown,
        )
        if node.tag in HIDDEN_TAGS or "hidden" in node.attrs:
            style.hidden = True
        display, display_unsure = declared.get("display", (None, False))
        if display is not None and display.value.lower() == "none":
            style.hidden = True
        visibility, _ = declared.get("visibility", (None, False))
        if visibility is not None and visibility.value.lower() in {"hidden", "collapse"}:
            style.hidden = True
        if node.tag in {"a", "area"} and "href" in node.attrs:
            # A link is blue unless the page says otherwise, through <body link> or a rule
            body_link = link_colour(self.page, self.page.first("body"))
            parsed_link = parse_colour(body_link.value) if body_link is not None else None
            if body_link is not None and parsed_link is not None:
                style.colour, style.colour_from = parsed_link, body_link
            else:
                style.colour, style.colour_from = (*LINK_BLUE, 1.0), None
        colour, colour_unsure = declared.get("color", (None, False))
        if colour_unsure:
            style.unknown = "a rule this cannot follow may set the colour"
        if colour is not None:
            value = colour.value.lower()
            if value in {"inherit", "currentcolor", "unset"}:
                style.colour, style.colour_from = parent.colour, parent.colour_from
            elif value == "initial":
                style.colour, style.colour_from = (*BLACK, 1.0), None
            else:
                parsed = parse_colour(value)
                if parsed is None:
                    style.colour, style.unknown = None, f"the colour {colour.value} is not plain"
                else:
                    style.colour, style.colour_from = parsed, colour
        self._background(node, declared, parent, style)
        self._font(node, declared, parent, style)
        self._styles[node.index] = style
        return style

    def _background(self, node: Node, declared, parent: Style, style: Style) -> None:
        image, image_unsure = declared.get("background-image", (None, False))
        if image is not None and _has_picture(image):
            style.background, style.unknown = None, "the text is on a picture or gradient"
            return
        colour, colour_unsure = declared.get("background-color", (None, False))
        if colour_unsure or image_unsure:
            style.unknown = style.unknown or "a rule this cannot follow may set the background"
        if colour is None:
            return
        value = _background_colour(colour)
        if value is None or value.lower() in {"inherit", "initial", "unset", "none"}:
            return
        parsed = parse_colour(value)
        if parsed is None:
            style.background, style.unknown = None, f"the background {value} is not plain"
            return
        if parsed[3] == 0:
            return
        if parent.background is None:
            style.background = None
            return
        style.background = blend(parsed, parent.background)
        style.background_from = colour

    def _font(self, node: Node, declared, parent: Style, style: Style) -> None:
        base = parent.font_px or BASE_PX
        size, _ = declared.get("font-size", (None, False))
        weight, _ = declared.get("font-weight", (None, False))
        size_value = _font_part(size, "size") if size is not None else None
        weight_value = _font_part(weight, "weight") if weight is not None else None
        if node.tag in SCALED:
            style.font_px = base * SCALED[node.tag]
        if node.tag == "font" and node.attrs.get("size", "").strip():
            style.font_px = _font_size_attribute(node.attrs["size"], base)
        if size_value is not None:
            style.font_px = _length(size_value, base)
        if node.tag in BOLD_TAGS:
            style.bold = True
        if weight_value is not None:
            value = weight_value.lower()
            if value in {"bold", "bolder"}:
                style.bold = True
            elif value in {"normal", "lighter"}:
                style.bold = False
            elif value.isdigit():
                style.bold = int(value) >= 600


def _has_picture(declaration: Declaration) -> bool:
    value = declaration.value.lower()
    if declaration.name == "background":
        return "url(" in value or "gradient(" in value or "image-set(" in value
    return value not in {"none", "initial", "unset", "inherit"}


def _background_colour(declaration: Declaration) -> str | None:
    # The colour in "background: #333 url(x.png)" is the word that reads as a colour
    if declaration.name != "background":
        return declaration.value
    found = None
    for token in re.findall(r"\w+\([^)]*\)|#[0-9a-fA-F]+|[\w-]+", declaration.value):
        if parse_colour(token) is not None:
            found = token
    return found


def _font_part(declaration: Declaration, part: str) -> str | None:
    # "font: bold 1.2em/1.4 Georgia" names a weight, then a size before the slash
    if declaration.name != "font":
        return declaration.value
    words = declaration.value.replace("/", " / ").split()
    if part == "weight":
        return next(
            (w for w in words if w.lower() in {"bold", "bolder", "lighter"} or w.isdigit()),
            "normal",
        )
    return next(
        (
            w
            for w in words
            if re.fullmatch(r"[\d.]+(px|pt|em|rem|%)", w.lower()) or w.lower() in KEYWORD_SIZES
        ),
        None,
    )


def _font_size_attribute(value: str, base: float) -> float:
    text = value.strip()
    try:
        number = int(text.lstrip("+-"))
    except ValueError:
        return base
    if text.startswith("+"):
        number = 3 + number
    elif text.startswith("-"):
        number = 3 - number
    return FONT_SIZES[max(1, min(7, number))]


def _length(value: str, base: float) -> float | None:
    text = value.strip().lower()
    if text in KEYWORD_SIZES:
        return KEYWORD_SIZES[text]
    if text == "larger":
        return base * 1.2
    if text == "smaller":
        return base / 1.2
    match = re.fullmatch(r"([-+]?(?:\d+\.?\d*|\.\d+))(px|pt|em|rem|%|)", text)
    if match is None:
        return None
    number, unit = float(match.group(1)), match.group(2)
    return {
        "px": number,
        "pt": number * 4 / 3,
        "em": number * base,
        "rem": number * BASE_PX,
        "%": number / 100 * base,
        "": number if number == 0 else None,
    }[unit]


def _longhands(name: str) -> list[str]:
    if name == "background":
        return ["background-color", "background-image"]
    if name == "font":
        return ["font-size", "font-weight"]
    return [name]


def _inline(page: Page, node: Node) -> list[Declaration]:
    if "style" not in node.attrs:
        return []
    for name, start, end in start_tag_attributes(page, node):
        if name != "style":
            continue
        written = page.source[start:end]
        value_at = written.find("=")
        value = written[value_at + 1 :].lstrip()
        offset = start + len(written) - len(value)
        if value[:1] in {'"', "'"}:
            value, offset = value[1:-1], offset + 1
        if "&" in value:
            # A style written with character references cannot be changed in place safely
            return [
                Declaration(d.name, d.value, d.important, -1, -1, "inline")
                for d in _declarations(node.attrs["style"], 0, "inline")
            ]
        return _declarations(value, offset, "inline")
    return []


def _presentational(page: Page, node: Node) -> list[tuple[str, Declaration]]:
    # The colour attributes of older pages, which any style rule overrides
    found: list[tuple[str, Declaration]] = []
    spans = {name: (start, end) for name, start, end in start_tag_attributes(page, node)}

    def add(attribute: str, property_name: str) -> None:
        if attribute not in node.attrs or attribute not in spans:
            return
        start, end = spans[attribute]
        written = page.source[start:end]
        value = written[written.find("=") + 1 :].lstrip()
        offset = start + len(written) - len(value)
        if value[:1] in {'"', "'"}:
            value, offset = value[1:-1], offset + 1
        found.append(
            (
                property_name,
                Declaration(
                    property_name, value.strip(), False, offset, offset + len(value), "attribute"
                ),
            )
        )

    if node.tag == "font":
        add("color", "color")
    if node.tag in {"body", "table", "tr", "td", "th"}:
        add("bgcolor", "background-color")
    if node.tag == "body":
        add("text", "color")
    return found


def link_colour(page: Page, body: Node | None) -> Declaration | None:
    # <body link="..."> sets the colour of every link
    if body is None or "link" not in body.attrs:
        return None
    for name, start, end in start_tag_attributes(page, body):
        if name == "link":
            written = page.source[start:end]
            value = written[written.find("=") + 1 :].lstrip()
            offset = start + len(written) - len(value)
            if value[:1] in {'"', "'"}:
                value, offset = value[1:-1], offset + 1
            return Declaration(
                "color", value.strip(), False, offset, offset + len(value), "attribute"
            )
    return None
