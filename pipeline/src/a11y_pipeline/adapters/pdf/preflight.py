from dataclasses import dataclass, field
from typing import Literal

import pikepdf

from a11y_pipeline.adapters.pdf.content import PageContent, read_page
from a11y_pipeline.bundle.bundle import Bundle

# What kind of PDF this is, before any work: one we can tag, one already tagged, a scan with
# no text to tag, or one we cannot open. The route decides how the rest of the run treats it.

MAX_PAGES = 500
# A page whose picture covers this much of it and that has no visible text is a scanned page
SCAN_SHARE = 0.85
Route = Literal["untagged", "tagged", "scanned", "blocked"]


@dataclass(frozen=True)
class PdfPreflightIssue:
    code: str
    severity: Literal["warning", "critical"]
    message: str
    source_file: str
    line: int = 0
    dependency: str | None = None


@dataclass(frozen=True)
class PdfPreflightResult:
    ok: bool
    route: Route = "blocked"
    pages: int = 0
    producer: str = ""
    missing_images: list[str] = field(default_factory=list)
    missing_critical: list[str] = field(default_factory=list)
    assets: list[str] = field(default_factory=list)
    issues: list[PdfPreflightIssue] = field(default_factory=list)


def preflight(bundle: Bundle) -> PdfPreflightResult:
    path = bundle.root / bundle.main_file
    name = bundle.main_file

    def blocked(code: str, message: str) -> PdfPreflightResult:
        issue = PdfPreflightIssue(code, "critical", message, name)
        return PdfPreflightResult(ok=False, issues=[issue], missing_critical=[name])

    try:
        pdf = pikepdf.open(path)
    except pikepdf.PasswordError:
        return blocked(
            "pdf_password",
            "This PDF needs a password to open. Save a copy without the password and upload it.",
        )
    except pikepdf.PdfError:
        return blocked("pdf_unreadable", "This file could not be read as a PDF.")
    with pdf:
        pages = len(pdf.pages)
        producer = str(pdf.docinfo.get("/Producer", "")) or str(pdf.docinfo.get("/Creator", ""))
        if pages == 0:
            return blocked("no_pages", "This PDF has no pages.")
        if pages > MAX_PAGES:
            return blocked(
                "too_many_pages", f"This PDF has {pages} pages; the limit is {MAX_PAGES}."
            )
        tagged = "/StructTreeRoot" in pdf.Root
        contents = [read_page(page) for page in pdf.pages]
    issues: list[PdfPreflightIssue] = []
    scanned = [number for number, page in enumerate(contents, start=1) if _scanned(page)]
    if len(scanned) > pages / 2:
        issue = PdfPreflightIssue(
            "pdf_scanned",
            "critical",
            "This PDF is made of scanned page images with no text in them, so there is nothing "
            "a screen reader can read. Run text recognition (OCR) on it, for example in Adobe "
            "Acrobat, and upload the result.",
            name,
        )
        return PdfPreflightResult(
            ok=False, route="scanned", pages=pages, producer=producer, issues=[issue]
        )
    if scanned:
        issues.append(
            PdfPreflightIssue(
                "pdf_scanned_pages",
                "warning",
                f"{len(scanned)} page(s) are scanned images with no text: "
                f"{', '.join(str(n) for n in scanned[:10])}. They are described as pictures.",
                name,
            )
        )
    rotated = [n for n, page in enumerate(contents, start=1) if page.rotation]
    if rotated:
        issues.append(
            PdfPreflightIssue(
                "pdf_rotated_pages",
                "warning",
                f"{len(rotated)} page(s) are turned sideways, so their reading order is checked "
                "less reliably.",
                name,
            )
        )
    if tagged:
        issue = PdfPreflightIssue(
            "pdf_already_tagged",
            "critical",
            "This PDF is already tagged. Updating tagged PDFs is not available yet; upload the "
            "original PowerPoint, Word or LaTeX file instead if you have it.",
            name,
        )
        return PdfPreflightResult(
            ok=False, route="tagged", pages=pages, producer=producer, issues=[issue]
        )
    return PdfPreflightResult(
        ok=True,
        route="untagged",
        pages=pages,
        producer=producer,
        issues=issues,
    )


def _scanned(page: PageContent) -> bool:
    # One picture fills the page and nothing on it is visible text
    box = page.page_box
    area = max(1.0, (box[2] - box[0]) * (box[3] - box[1]))
    covered = any(
        piece.kind == "image"
        and piece.bbox is not None
        and (piece.bbox[2] - piece.bbox[0]) * (piece.bbox[3] - piece.bbox[1]) >= SCAN_SHARE * area
        for piece in page.pieces
    )
    visible = any(piece.kind == "text" and not piece.invisible for piece in page.pieces)
    return covered and not visible
