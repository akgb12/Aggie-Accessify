import base64
import html
import mimetypes
import posixpath
import re
from pathlib import Path, PurePosixPath
from urllib.parse import quote

from latex2mathml.converter import convert
from markdown_it import MarkdownIt
from mdit_py_plugins.dollarmath import dollarmath_plugin
from mdit_py_plugins.footnote import footnote_plugin
from mdit_py_plugins.front_matter import front_matter_plugin
from mdit_py_plugins.tasklists import tasklists_plugin

from a11y_pipeline.adapters.markdown.obsidian import (
    embed_parts,
    find_asset,
    is_image,
    obsidian_plugin,
    wikilink_words,
)
from a11y_pipeline.adapters.markdown.parser import (
    guard_maths_blocks,
    hide_comments,
    protect_maths,
)

# The Markdown as a web page a screen reader can use: the page's language and title, its
# content in a main landmark under one top-level heading, maths as MathML that is read aloud
# with its spoken reading, header cells that name their columns, code a keyboard can scroll,
# and pictures carried inside the file, so the page works wherever it is opened.

STYLE = """
body { font-family: system-ui, sans-serif; line-height: 1.6; color: #202020;
  background: #ffffff; margin: 0; }
main { max-width: 48rem; margin: 0 auto; padding: 2rem 1rem; }
img { max-width: 100%; height: auto; }
pre { background: #f6f6f6; padding: 0.75rem; overflow: auto; }
code { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
table { border-collapse: collapse; }
th, td { border: 1px solid #858585; padding: 0.25rem 0.5rem; }
a { color: #500000; }
a:focus, pre:focus { outline: 2px solid #500000; outline-offset: 2px; }
blockquote { margin: 1rem 0; padding: 0.25rem 1rem; border: 1px solid #d1d1d1; }
mark { background: #fff3b0; color: #202020; }
.math-display { display: block; margin: 1rem 0; overflow-x: auto; }
"""
IMG_SRC = re.compile(r'(<img\b[^>]*\bsrc=")([^"]+)(")', re.IGNORECASE)


def render_page(
    markdown: str,
    folder: Path,
    title: str,
    language: str,
    spoken: dict[str, str],
    root: Path | None = None,
) -> str:
    # spoken maps each display equation's LaTeX to how it is read aloud; folder holds the
    # notes and root the whole upload, where their pictures are found
    root = root or folder
    files = Files(root, folder)
    parser = _parser(spoken, files)
    body = parser.render(protect_maths(hide_comments(markdown)))
    body = re.sub(r"<th(?![^>]*\bscope=)(?=[\s>])", '<th scope="col"', body)
    body = body.replace("<pre>", '<pre tabindex="0">')
    body = IMG_SRC.sub(lambda match: _embedded(match, files), body)
    if not re.search(r"<h1[\s>]", body):
        body = f"<h1>{html.escape(title)}</h1>\n{body}"
    return (
        "<!DOCTYPE html>\n"
        f'<html lang="{html.escape(language or "en")}">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{html.escape(title)}</title>\n<style>{STYLE}</style>\n</head>\n"
        f"<body>\n<main>\n{body}</main>\n</body>\n</html>\n"
    )


class Files:
    # The upload's files, listed once, to find a picture the way the notes point at it
    def __init__(self, root: Path, folder: Path) -> None:
        self.root = root.resolve()
        self.folder = folder.resolve()
        self.note = (self.folder / "notes.md").relative_to(self.root).as_posix()
        self._assets: set[str] | None = None

    def find(self, src: str) -> str | None:
        # The picture's path from the notes' folder, or None when it is not in the upload
        if self._assets is None:
            self._assets = {
                path.relative_to(self.root).as_posix()
                for path in self.root.rglob("*")
                if path.is_file()
            }
        asset = find_asset(src, self.note, self._assets)
        if asset is None:
            return None
        start = PurePosixPath(self.note).parent.as_posix()
        return posixpath.relpath(asset, start or ".")


def _parser(spoken: dict[str, str], files: Files) -> MarkdownIt:
    parser = MarkdownIt("commonmark", {"html": True}).enable(["table", "strikethrough"])
    parser.use(front_matter_plugin)
    parser.use(dollarmath_plugin, double_inline=True)
    parser.use(footnote_plugin)
    parser.use(tasklists_plugin)
    parser.use(obsidian_plugin)
    guard_maths_blocks(parser)
    fence = parser.renderer.rules.get("fence")

    def inline(renderer, tokens, index, options, env):
        return _maths(tokens[index].content, False, spoken)

    def displayed(renderer, tokens, index, options, env):
        # Displayed maths inside a paragraph stays inside it, as a block-styled span
        return _maths(tokens[index].content, True, spoken, inside=True)

    def block(renderer, tokens, index, options, env):
        return _maths(tokens[index].content, True, spoken)

    def math_fence(renderer, tokens, index, options, env):
        token = tokens[index]
        info = token.info.strip().lower()
        if info == "math":
            return _maths(token.content, True, spoken)
        if info == "text-diagram":
            # A drawing made of characters is read from its description just before it
            return f'<pre class="diagram" aria-hidden="true">{html.escape(token.content)}</pre>\n'
        return fence(tokens, index, options, env)

    def embed(renderer, tokens, index, options, env):
        # An Obsidian picture shown as a picture; another note or file only by its name
        token = tokens[index]
        target = str(token.meta["target"])
        if not is_image(target):
            return html.escape(PurePosixPath(target.split("#", 1)[0]).name or target)
        alt, width = embed_parts(str(token.meta["extra"]))
        src = files.find(target) or target
        size = f' width="{width}"' if width else ""
        return (
            f'<img src="{html.escape(quote(src, safe="/"))}" alt="{html.escape(alt or "")}"{size}>'
        )

    def wikilink(renderer, tokens, index, options, env):
        # A link to another note reads as its name; that note is not part of this page
        return html.escape(wikilink_words(tokens[index]))

    parser.add_render_rule("obsidian_embed", embed)
    parser.add_render_rule("wikilink", wikilink)
    parser.add_render_rule("math_inline", inline)
    parser.add_render_rule("math_inline_double", displayed)
    parser.add_render_rule("math_block", block)
    parser.add_render_rule("math_block_label", block)
    parser.add_render_rule("fence", math_fence)
    return parser


def _maths(tex: str, display: bool, spoken: dict[str, str], inside: bool = False) -> str:
    # GitHub's $`x`$ reaches here with its backticks
    source = tex.strip().strip("`").strip()
    reading = spoken.get(source, "")
    try:
        mathml = convert(source, display="block" if display else "inline")
    except Exception:  # noqa: BLE001 - any maths it cannot convert is shown as written
        label = html.escape(reading or source)
        return f'<code role="math" aria-label="{label}">{html.escape(source)}</code>'
    alt = html.escape(source)
    mathml = mathml.replace("<math ", f'<math alttext="{alt}" ', 1)
    if reading:
        mathml = mathml.replace("<math ", f'<math aria-label="{html.escape(reading)}" ', 1)
    if display and inside:
        return f'<span class="math-display">{mathml}</span>'
    if display:
        return f'<div class="math-display">{mathml}</div>\n'
    return mathml


def _embedded(match: re.Match[str], files: Files) -> str:
    src = html.unescape(match.group(2))
    if src.startswith(("http://", "https://", "data:")):
        return match.group(0)
    found = files.find(src)
    if found is None:
        return match.group(0)
    path = (files.folder / found).resolve()
    if not path.is_file() or files.root not in path.parents:
        return match.group(0)
    kind = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    data = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"{match.group(1)}data:{kind};base64,{data}{match.group(3)}"
