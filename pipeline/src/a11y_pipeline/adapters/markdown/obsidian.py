import re
from pathlib import PurePosixPath
from urllib.parse import unquote

from markdown_it import MarkdownIt
from markdown_it.rules_core import StateCore
from markdown_it.rules_inline import StateInline
from markdown_it.token import Token

# What notes written in Obsidian add to Markdown. "![[shot.png]]" shows a picture found by its
# name anywhere in the vault, "![[shot.png|300]]" at a width, "[[Other note|its name]]" links
# to a note, "==words==" highlights them and "> [!note] Title" starts a callout. Comments
# between "%%" and block ids such as "^a1b2c3" are never shown.

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".bmp", ".avif"}
WIKI = re.compile(r"(!?)\[\[([^\[\]\n|]+?)(?:\|([^\[\]\n]*))?\]\]")
# A width, or a width and height, given after "|"
SIZE = re.compile(r"^\s*(\d{1,5})(?:x(\d{1,5}))?\s*$")
# "Alt|300" in a picture's alt text is Obsidian's width
ALT_SIZE = re.compile(r"^(.*?)\|\s*(\d{1,5})(?:x(\d{1,5}))?\s*$", re.DOTALL)
LETTER = re.compile(r"[^\W\d_]")
CALLOUT = re.compile(r"^\[!([\w-]+)\][+-]?[ \t]*")


def obsidian_plugin(parser: MarkdownIt) -> None:
    parser.inline.ruler.before("link", "obsidian_wiki", _wiki)
    parser.inline.ruler.before("link", "obsidian_highlight", _highlight)
    parser.core.ruler.push("obsidian_sizes_and_callouts", _sizes_and_callouts)


def is_image(target: str) -> bool:
    return PurePosixPath(target.split("#", 1)[0]).suffix.lower() in IMAGE_SUFFIXES


def embed_parts(extra: str) -> tuple[str | None, int | None]:
    # What follows "|" in an embed: a width, words for its alt text, or both
    alt: list[str] = []
    width = None
    for part in extra.split("|") if extra else []:
        size = SIZE.match(part)
        if size and width is None:
            width = int(size.group(1))
        elif part.strip():
            alt.append(part.strip())
    return (" ".join(alt) or None), width


def split_alt_size(alt: str) -> tuple[str, int | None]:
    match = ALT_SIZE.match(alt)
    if match is None:
        return alt, None
    return match.group(1), int(match.group(2))


def find_asset(src: str, main_file: str, assets: set[str]) -> str | None:
    # The uploaded file a picture points at: beside the note, from the top of the folder, or,
    # as Obsidian finds it, by its name anywhere, the one nearest the note first
    if not src or src.startswith(("http://", "https://", "data:")):
        return None
    path = unquote(src.split("#", 1)[0].split("?", 1)[0]).replace("\\", "/")
    for base in (main_file, ""):
        resolved = resolve(path, base)
        if resolved in assets:
            return resolved
    tail = resolve(path, "").lower()
    if not tail:
        return None
    matches = [a for a in assets if a.lower() == tail or a.lower().endswith("/" + tail)]
    if not matches:
        return None
    folder = PurePosixPath(main_file).parent.parts

    def nearness(asset: str) -> tuple[int, int, str]:
        parts = PurePosixPath(asset).parent.parts
        shared = 0
        for mine, theirs in zip(folder, parts, strict=False):
            if mine != theirs:
                break
            shared += 1
        return -shared, len(parts), asset

    return min(matches, key=nearness)


def resolve(path: str, main_file: str) -> str:
    # A path relative to a note, as a path from the top of the folder
    folder = PurePosixPath(main_file).parent
    parts: list[str] = []
    for part in (folder / path).parts:
        if part == "..":
            if parts:
                parts.pop()
        elif part not in {".", "", "/"}:
            parts.append(part)
    return "/".join(parts)


def _wiki(state: StateInline, silent: bool) -> bool:
    if state.src[state.pos] not in "![":
        return False
    match = WIKI.match(state.src, state.pos)
    # "[[1, 2]]" is a list of numbers, not a link
    if match is None or match.end() > state.posMax or not LETTER.search(match.group(2)):
        return False
    if not silent:
        # In a table the "|" is written "\|"
        target = match.group(2).strip().rstrip("\\").strip()
        extra = (match.group(3) or "").strip()
        token = state.push("obsidian_embed" if match.group(1) else "wikilink", "", 0)
        token.content = target
        token.meta = {"target": target, "extra": extra, "raw": match.group(0)}
    state.pos = match.end()
    return True


def wikilink_words(token: Token) -> str:
    # A link reads as the name it is given, or the note's name without its heading
    extra = str(token.meta.get("extra", ""))
    if extra:
        return extra
    target = str(token.meta.get("target", ""))
    name = target.split("#", 1)[0].split("^", 1)[0]
    return PurePosixPath(name).name or target.lstrip("#^")


def _highlight(state: StateInline, silent: bool) -> bool:
    start = state.pos
    src = state.src
    if not src.startswith("==", start) or start + 2 >= state.posMax:
        return False
    # "x==y" compares; a highlight starts and ends at the edges of words
    if src[start + 2].isspace() or src[start + 2] == "=" or (start and src[start - 1].isalnum()):
        return False
    close = src.find("==", start + 3, state.posMax)
    while close != -1 and (
        src[close - 1].isspace() or (close + 2 < len(src) and src[close + 2].isalnum())
    ):
        close = src.find("==", close + 1, state.posMax)
    if close == -1:
        return False
    if not silent:
        state.push("mark_open", "mark", 1)
        end = state.posMax
        state.pos = start + 2
        state.posMax = close
        state.md.inline.tokenize(state)
        state.posMax = end
        state.push("mark_close", "mark", -1)
    state.pos = close + 2
    return True


def _sizes_and_callouts(state: StateCore) -> None:
    # A picture's "|300" is its width, not words of its description; a callout's "[!note]"
    # becomes its title in bold
    tokens = state.tokens
    for index, token in enumerate(tokens):
        if token.type == "inline":
            for child in token.children or []:
                if child.type == "image" and child.children:
                    last = child.children[-1]
                    if last.type == "text":
                        alt, width = split_alt_size(last.content)
                        if width is not None:
                            last.content = alt
                            child.attrSet("width", str(width))
        if (
            token.type == "blockquote_open"
            and index + 2 < len(tokens)
            and tokens[index + 1].type == "paragraph_open"
        ):
            _callout(tokens[index + 2])


def _callout(inline: Token) -> None:
    children = inline.children or []
    if not children or children[0].type != "text":
        return
    first = children[0]
    match = CALLOUT.match(first.content)
    if match is None:
        return
    rest = first.content[match.end() :]
    kind = match.group(1).replace("-", " ").capitalize()
    title = rest.strip() or kind
    opened = Token("strong_open", "strong", 1, markup="**")
    words = Token("text", "", 0, content=title)
    closed = Token("strong_close", "strong", -1, markup="**")
    inline.children = [opened, words, closed, *children[1:]]
