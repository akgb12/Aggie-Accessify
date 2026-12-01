import codecs
import re
import zipfile
from collections.abc import Iterator
from pathlib import Path, PurePosixPath

from pylatexenc.latexwalker import (
    LatexEnvironmentNode,
    LatexGroupNode,
    LatexMacroNode,
    LatexWalker,
    get_default_latex_context_db,
)
from pylatexenc.macrospec import MacroSpec

from a11y_pipeline.bundle.text_decode import decode_text


class MainFileError(ValueError):
    pass


class MainFileNotFoundError(MainFileError):
    pass


class MultipleMainFilesError(MainFileError):
    pass


def _latex_context():
    # Add the class argument needed for reliable detection
    context = get_default_latex_context_db()
    context.add_context_category(
        "a11y-main-file",
        macros=[MacroSpec("documentclass", "[{")],
        prepend=True,
    )
    return context


def _group_text(node: LatexGroupNode | None) -> str:
    # Read the contents of a parsed argument group
    if node is None:
        return ""
    text = node.latex_verbatim()
    if len(text) >= 2 and text[0] == "{" and text[-1] == "}":
        return text[1:-1].strip()
    return text.strip()


def _walk_nodes(nodes: list) -> Iterator:
    # Visit parsed nodes and their nested content
    for node in nodes:
        yield node
        if isinstance(node, LatexEnvironmentNode) or isinstance(node, LatexGroupNode):
            yield from _walk_nodes(node.nodelist)
        if isinstance(node, LatexMacroNode) and node.nodeargd is not None:
            for argument in node.nodeargd.argnlist:
                if isinstance(argument, LatexGroupNode):
                    yield from _walk_nodes(argument.nodelist)


def is_beamer_main_file(path: Path) -> bool:
    # Check for a Beamer class and document environment
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return False
    walker = LatexWalker(text, latex_context=_latex_context(), tolerant_parsing=True)
    nodes, _, _ = walker.get_latex_nodes()
    has_beamer_class = False
    has_document = False
    for node in _walk_nodes(nodes):
        if isinstance(node, LatexMacroNode) and node.macroname == "documentclass":
            arguments = node.nodeargd.argnlist
            if len(arguments) > 1 and _group_text(arguments[1]) == "beamer":
                has_beamer_class = True
        if isinstance(node, LatexEnvironmentNode) and node.environmentname == "document":
            has_document = True
    return has_beamer_class and has_document


PPTX_SUFFIX = ".pptx"
DOCX_SUFFIX = ".docx"
# Office files the pipeline reads directly: PowerPoint decks and Word documents
OFFICE_SUFFIXES = (PPTX_SUFFIX, DOCX_SUFFIX)
OFFICE_NAMES = {PPTX_SUFFIX: "PowerPoint (.pptx) deck", DOCX_SUFFIX: "Word (.docx) document"}


def is_office_main_file(path: Path) -> bool:
    # A deck or Word document is an OOXML zip; ignore Office's "~$" lock files
    return (
        path.suffix.lower() in OFFICE_SUFFIXES
        and not path.name.startswith("~$")
        and path.is_file()
        and zipfile.is_zipfile(path)
    )


PDF_SUFFIX = ".pdf"


def is_pdf_main_file(path: Path) -> bool:
    # A PDF handed in as the material itself starts with the PDF header
    if path.suffix.lower() != PDF_SUFFIX or not path.is_file():
        return False
    with path.open("rb") as source:
        return source.read(1024).lstrip().startswith(b"%PDF-")


def list_pdf_main_files(root: Path) -> list[str]:
    # PDFs are the material only when no LaTeX source came with them; beside a .tex file a
    # PDF is a figure or the compiled slides
    if any(path.is_file() for path in root.rglob("*.tex")):
        return []
    return [
        path.relative_to(root).as_posix()
        for path in sorted(root.rglob("*"))
        if "__MACOSX" not in path.parts and is_pdf_main_file(path)
    ]


# Markdown and the notebooks-as-text formats built on it: Quarto and R Markdown
MARKDOWN_SUFFIXES = (".md", ".markdown", ".qmd", ".rmd")


# Plain text notes
TEXT_SUFFIXES = (".txt", ".text")
# Text files that come with software or data rather than being anyone's notes
NOT_NOTES = re.compile(
    r"^(licen[cs]e|copying|notice|authors|contributors|requirements|constraints|cmakelists"
    r"|robots|third[-_ ]?party[-_ ]?notices|entry_points|top_level|dependency_links|sources"
    r"|installer|wheel|record)([-_.].*)?$",
    re.IGNORECASE,
)
SOFTWARE_FOLDERS = {"node_modules", "site-packages", "__pycache__", "__MACOSX"}


def is_markdown_main_file(path: Path) -> bool:
    # A Markdown file is text; one that is not UTF-8 or that holds NUL bytes is not
    if path.suffix.lower() not in MARKDOWN_SUFFIXES or not path.is_file():
        return False
    try:
        head = path.read_bytes()[:4096]
        # A character cut off at the end of the first bytes is not a fault
        codecs.getincrementaldecoder("utf-8")().decode(head, final=False)
    except (OSError, UnicodeDecodeError):
        return False
    return b"\x00" not in head


def is_text_main_file(path: Path) -> bool:
    if path.suffix.lower() not in TEXT_SUFFIXES or not path.is_file():
        return False
    try:
        data = path.read_bytes()
    except OSError:
        return False
    return bool(data.strip()) and decode_text(data) is not None


# Web pages, opened in a browser on their own
HTML_SUFFIXES = (".html", ".htm")


def is_html_main_file(path: Path) -> bool:
    # A web page is text with at least one tag; a page saved by a browser beside a folder of
    # its files is a page all the same
    if path.suffix.lower() not in HTML_SUFFIXES or not path.is_file():
        return False
    try:
        head = path.read_bytes()[:65536]
    except OSError:
        return False
    if head.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return True
    return bool(head.strip()) and b"\x00" not in head and b"<" in head


def is_html_path(relative: str) -> bool:
    # Pages that come with software (documentation in node_modules, a build folder) are not
    # anyone's course material
    path = PurePosixPath(relative)
    if path.suffix.lower() not in HTML_SUFFIXES:
        return False
    return not any(part.startswith(".") or part in SOFTWARE_FOLDERS for part in path.parts)


def list_html_main_files(root: Path) -> list[str]:
    found = []
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root).as_posix()
        if is_html_path(relative) and is_html_main_file(path):
            found.append(relative)
    return found


def is_notes_path(relative: str) -> bool:
    # Notes are Markdown or plain text files outside hidden folders, such as an Obsidian vault's
    # .obsidian and .trash; Excalidraw drawings, which Obsidian also saves as Markdown, and the
    # text files that come with software are not notes
    path = PurePosixPath(relative)
    suffix = path.suffix.lower()
    if any(part.startswith(".") or part in SOFTWARE_FOLDERS for part in path.parts):
        return False
    if any(part.endswith((".dist-info", ".egg-info")) for part in path.parts):
        return False
    if suffix in MARKDOWN_SUFFIXES:
        return not path.name.lower().endswith(".excalidraw.md")
    return suffix in TEXT_SUFFIXES and not NOT_NOTES.match(path.stem)


def list_notes_main_files(root: Path) -> list[str]:
    # Notes, in Markdown or plain text, are the material only when nothing else is: beside
    # slides, a document or a PDF a README describes them
    found = []
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root).as_posix()
        if is_notes_path(relative) and (is_markdown_main_file(path) or is_text_main_file(path)):
            found.append(relative)
    return found


def _validated_override(root: Path, main_file: str) -> str:
    # Validate an explicitly selected main source
    root_resolved = root.resolve()
    candidate = (root / main_file).resolve()
    if not candidate.is_relative_to(root_resolved):
        raise MainFileError(f"Main file escapes the bundle root: {main_file}")
    if not candidate.is_file():
        raise MainFileNotFoundError(f"Main file does not exist: {main_file}")
    suffix = candidate.suffix.lower()
    if suffix in OFFICE_SUFFIXES:
        if not is_office_main_file(candidate):
            raise MainFileNotFoundError(f"File is not a {OFFICE_NAMES[suffix]}: {main_file}")
    elif suffix == PDF_SUFFIX:
        if not is_pdf_main_file(candidate):
            raise MainFileNotFoundError(f"File is not a PDF: {main_file}")
    elif suffix in MARKDOWN_SUFFIXES:
        if not is_markdown_main_file(candidate):
            raise MainFileNotFoundError(f"File is not a Markdown text file: {main_file}")
    elif suffix in TEXT_SUFFIXES:
        if not is_text_main_file(candidate):
            raise MainFileNotFoundError(f"File is not a plain text file: {main_file}")
    elif suffix in HTML_SUFFIXES:
        if not is_html_main_file(candidate):
            raise MainFileNotFoundError(f"File is not a web page: {main_file}")
    elif not is_beamer_main_file(candidate):
        raise MainFileNotFoundError(f"File is not a Beamer main file: {main_file}")
    return candidate.relative_to(root_resolved).as_posix()


def list_beamer_main_files(root: Path) -> list[str]:
    # List every Beamer entry point in a bundle, sorted by path
    candidates: list[str] = []
    for path in sorted(root.rglob("*.tex")):
        if path.is_file() and is_beamer_main_file(path):
            candidates.append(path.relative_to(root).as_posix())
    return candidates


def list_office_main_files(root: Path) -> list[str]:
    # List every PowerPoint deck and Word document in a bundle, sorted by path
    return [
        path.relative_to(root).as_posix()
        for path in sorted(root.rglob("*"))
        if "__MACOSX" not in path.parts and is_office_main_file(path)
    ]


def list_main_files(root: Path) -> list[str]:
    # Every translatable entry point: Beamer sources, PowerPoint decks, Word documents, PDFs
    # and web pages, or notes in Markdown or plain text when there is none of those
    found = [
        *list_beamer_main_files(root),
        *list_office_main_files(root),
        *list_pdf_main_files(root),
        *list_html_main_files(root),
    ]
    return sorted(found or list_notes_main_files(root))


def find_main_file(root: Path, main_file: str | None = None) -> str:
    # Find the only entry point (Beamer source, PowerPoint deck, Word document or PDF) in a bundle
    if not root.is_dir():
        raise MainFileNotFoundError(f"Bundle root is not a directory: {root}")
    if main_file is not None:
        return _validated_override(root, main_file)

    candidates = list_main_files(root)
    if not candidates:
        raise MainFileNotFoundError(
            "No Beamer main file, PowerPoint deck, Word document, PDF, web page, Markdown or text "
            "file found"
        )
    if len(candidates) > 1:
        names = ", ".join(candidates)
        raise MultipleMainFilesError(f"Several main files found: {names}")
    return candidates[0]
