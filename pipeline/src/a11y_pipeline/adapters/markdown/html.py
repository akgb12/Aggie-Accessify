import base64
import html
import mimetypes
import re
from pathlib import Path

from latex2mathml.converter import convert
from markdown_it import MarkdownIt
from mdit_py_plugins.dollarmath import dollarmath_plugin
from mdit_py_plugins.footnote import footnote_plugin
from mdit_py_plugins.front_matter import front_matter_plugin
from mdit_py_plugins.tasklists import tasklists_plugin

from a11y_pipeline.adapters.markdown.parser import guard_maths_blocks, protect_maths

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
.math-display { display: block; margin: 1rem 0; overflow-x: auto; }
"""
IMG_SRC = re.compile(r'(<img\b[^>]*\bsrc=")([^"]+)(")', re.IGNORECASE)


def render_page(
    markdown: str,
    folder: Path,
    title: str,
    language: str,
    spoken: dict[str, str],
) -> str:
    # spoken maps each display equation's LaTeX to how it is read aloud
    parser = _parser(spoken)
    body = parser.render(protect_maths(markdown))
    body = re.sub(r"<th(?=[\s>])", '<th scope="col"', body)
    body = body.replace("<pre>", '<pre tabindex="0">')
    body = IMG_SRC.sub(lambda match: _embedded(match, folder), body)
    if not re.search(r"<h1[\s>]", body):
        body = f"<h1>{html.escape(title)}</h1>\n{body}"
    return (
        "<!DOCTYPE html>\n"
        f'<html lang="{html.escape(language or "en")}">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{html.escape(title)}</title>\n<style>{STYLE}</style>\n</head>\n"
        f"<body>\n<main>\n{body}</main>\n</body>\n</html>\n"
    )


def _parser(spoken: dict[str, str]) -> MarkdownIt:
    parser = MarkdownIt("commonmark", {"html": True}).enable(["table", "strikethrough"])
    parser.use(front_matter_plugin)
    parser.use(dollarmath_plugin, double_inline=True)
    parser.use(footnote_plugin)
    parser.use(tasklists_plugin)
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
        if token.info.strip().lower() == "math":
            return _maths(token.content, True, spoken)
        return fence(tokens, index, options, env)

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


def _embedded(match: re.Match[str], folder: Path) -> str:
    src = html.unescape(match.group(2))
    if src.startswith(("http://", "https://", "data:")):
        return match.group(0)
    path = (folder / src.split("?", 1)[0].split("#", 1)[0]).resolve()
    if not path.is_file() or folder.resolve() not in path.parents:
        return match.group(0)
    kind = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    data = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"{match.group(1)}data:{kind};base64,{data}{match.group(3)}"
