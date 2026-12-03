from dataclasses import dataclass, field

from a11y_pipeline.adapters.html.css import Declaration, Styles, blend
from a11y_pipeline.adapters.html.source import Node, Page, Text, start_tag_attributes
from a11y_pipeline.evaluation.contrast import contrast_ratio, readable_colour, required_ratio

# Text too faint to read on its background, found from the page's own colours and fixed where
# the colour is written: the one CSS value, style attribute or <font color> changes to the
# nearest shade that passes, for every piece of text that colour paints, so no other text gets
# worse. Text left in the browser's own colour (black, or a link's blue) on a background the
# page sets gets a colour of its own, on the link or on the element that sets the background.
# Text whose colours this cannot know for certain is left alone.

# Text in these is not shown as page text, or is shown by the browser in its own colours
SKIPPED_PARENTS = {"option", "script", "style", "title", "textarea"}


@dataclass(frozen=True)
class ColourFix:
    start: int
    end: int
    old: str
    new: str
    node: int
    words: str
    ratio_before: float
    ratio_after: float

    def as_dict(self) -> dict[str, object]:
        return {
            "start": self.start,
            "end": self.end,
            "old": self.old,
            "new": self.new,
            "node": self.node,
            "words": self.words,
            "ratio_before": round(self.ratio_before, 2),
            "ratio_after": round(self.ratio_after, 2),
        }


@dataclass(frozen=True)
class Unfixed:
    node: int
    words: str
    ratio: float
    required: float
    reason: str


@dataclass
class ContrastPlan:
    fixes: list[ColourFix] = field(default_factory=list)
    unfixed: list[Unfixed] = field(default_factory=list)


@dataclass(frozen=True)
class _Use:
    node: Node
    background: tuple[int, int, int]
    # The colour as it shows over the background
    shown: tuple[int, int, int]
    required: float
    ratio: float
    words: str


def plan_contrast(page: Page, styles: Styles) -> ContrastPlan:
    plan = ContrastPlan()
    uses: dict[tuple[int, int] | None, list[_Use]] = {}
    sources: dict[tuple[int, int], Declaration] = {}
    for node in page.nodes:
        words = _direct_words(node)
        if not words or node.tag in SKIPPED_PARENTS or "disabled" in node.attrs:
            continue
        style = styles.style(node)
        if style.hidden or style.unknown or style.colour is None or style.background is None:
            continue
        shown = blend(style.colour, style.background)
        points = (style.font_px or 16.0) * 0.75
        use = _Use(
            node=node,
            background=style.background,
            shown=shown,
            required=required_ratio(points, style.bold),
            ratio=contrast_ratio(shown, style.background),
            words=words[:60],
        )
        declaration = style.colour_from
        key = (declaration.start, declaration.end) if declaration is not None else None
        if declaration is not None and key is not None:
            sources[key] = declaration
        uses.setdefault(key, []).append(use)
    for key, group in uses.items():
        failing = [use for use in group if use.ratio < use.required]
        if not failing:
            continue
        worst = min(failing, key=lambda use: use.ratio / use.required)
        if key is None:
            _default_colours(page, styles, group, plan)
            continue
        declaration = sources[key]
        if declaration.start < 0:
            plan.unfixed.append(
                Unfixed(
                    worst.node.index,
                    worst.words,
                    worst.ratio,
                    worst.required,
                    "its colour is written in a way that cannot be changed in place",
                )
            )
            continue
        fix = _readable_for_all(group, worst)
        if fix is None:
            plan.unfixed.append(
                Unfixed(
                    worst.node.index,
                    worst.words,
                    worst.ratio,
                    worst.required,
                    "the same colour is used on backgrounds too different for one shade",
                )
            )
            continue
        colour, after = fix
        plan.fixes.append(
            ColourFix(
                start=declaration.start,
                end=declaration.end,
                old=page.source[declaration.start : declaration.end],
                new="#" + "".join(f"{value:02x}" for value in colour),
                node=worst.node.index,
                words=worst.words,
                ratio_before=worst.ratio,
                ratio_after=after,
            )
        )
    plan.fixes.sort(key=lambda fix: fix.start)
    return plan


def _default_colours(page: Page, styles: Styles, group: list[_Use], plan: ContrastPlan) -> None:
    # Text in the browser's own colour: a link gets its own readable colour, other text takes
    # one from the element whose background it is on, so all the text inside it agrees
    owners: dict[int, list[_Use]] = {}
    for use in group:
        owner = _link(use.node) or _background_owner(styles, use.node)
        if owner is not None:
            owners.setdefault(owner.index, []).append(use)
    for index, uses in owners.items():
        failing = [use for use in uses if use.ratio < use.required]
        if not failing:
            continue
        worst = min(failing, key=lambda use: use.ratio / use.required)
        owner = page.nodes[index]
        fix = _readable_for_all(uses, worst)
        edit = _colour_attribute(page, owner, fix[0]) if fix is not None else None
        if fix is None or edit is None:
            plan.unfixed.append(
                Unfixed(
                    worst.node.index,
                    worst.words,
                    worst.ratio,
                    worst.required,
                    "the text keeps the browser's own colour, and no single shade could be "
                    "set for it",
                )
            )
            continue
        start, end, new = edit
        plan.fixes.append(
            ColourFix(
                start=start,
                end=end,
                old=page.source[start:end],
                new=new,
                node=worst.node.index,
                words=worst.words,
                ratio_before=worst.ratio,
                ratio_after=fix[1],
            )
        )


def _link(node: Node) -> Node | None:
    return next(
        (n for n in [node, *node.ancestors()] if n.tag in {"a", "area"} and "href" in n.attrs),
        None,
    )


def _background_owner(styles: Styles, node: Node) -> Node | None:
    # The element whose background colour the text is on
    background = styles.style(node).background_from
    if background is None:
        return None
    for candidate in [node, *node.ancestors()]:
        if candidate.tag == "#document":
            return None
        declared, _ = styles.declared(candidate).get("background-color", (None, False))
        if declared is background:
            return candidate
    return None


def _colour_attribute(
    page: Page, node: Node, colour: tuple[int, int, int]
) -> tuple[int, int, str] | None:
    # The edit giving an element a colour of its own: added to the start of its style
    # attribute, or as a new style attribute
    if node.start < 0:
        return None
    value = "color: #" + "".join(f"{part:02x}" for part in colour)
    for name, start, end in start_tag_attributes(page, node):
        if name != "style":
            continue
        written = page.source[start:end]
        equals = written.find("=")
        if equals < 0:
            return start, end, f'style="{value}"'
        raw = written[equals + 1 :].strip()
        quote = raw[0] if raw[:1] in {'"', "'"} else '"'
        inner = raw[1:-1] if raw[:1] in {'"', "'"} else raw
        if quote == '"' and '"' in inner:
            return None
        return start, end, f"style={quote}{value}; {inner}{quote}"
    raw = page.source[node.start : node.start_end]
    closing = len(raw) - 2 if raw.endswith("/>") else len(raw) - 1
    while closing > 0 and raw[closing - 1].isspace():
        closing -= 1
    at = node.start + closing
    return at, at, f' style="{value}"'


def _readable_for_all(group: list[_Use], worst: _Use) -> tuple[tuple[int, int, int], float] | None:
    # One shade, solid, that passes on every background the colour is used on, starting from
    # how it looks where it fails most
    start = worst.shown
    for target in sorted(group, key=lambda use: use.ratio / use.required):
        candidate = readable_colour(start, target.background, max(u.required for u in group))
        if candidate is None:
            continue
        ratios = [contrast_ratio(candidate, use.background) for use in group]
        if all(ratio >= use.required for ratio, use in zip(ratios, group, strict=True)):
            return candidate, contrast_ratio(candidate, worst.background)
    return None


def _direct_words(node: Node) -> str:
    return " ".join(
        "".join(child.text for child in node.children if isinstance(child, Text)).split()
    )
