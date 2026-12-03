from dataclasses import dataclass, field
from typing import Literal

import pikepdf

from a11y_pipeline.adapters.pdf.content import PageContent, read_page
from a11y_pipeline.bundle.bundle import Bundle
from a11y_pipeline.render.ocr import find_tesseract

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
    # Scanned pages whose text is read by OCR
    scanned_pages: list[int] = field(default_factory=list)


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
    ocr = bool(scanned) and find_tesseract() is not None
    if ocr:
        issues.append(
            PdfPreflightIssue(
                "pdf_ocr_pages",
                "warning",
                f"{len(scanned)} page(s) are scanned images: "
                f"{', '.join(str(n) for n in scanned[:10])}. Their text was read by text "
                "recognition (OCR) and added to the PDF; check it.",
                name,
            )
        )
    elif len(scanned) > pages / 2:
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
    elif scanned:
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
        issues.append(
            PdfPreflightIssue(
                "pdf_retagged",
                "warning",
                "This PDF was already tagged. Its tags are rebuilt so they follow the page, "
                "keeping the descriptions its pictures had and what it marked as decoration.",
                name,
            )
        )
    return PdfPreflightResult(
        ok=True,
        route="tagged" if tagged else "untagged",
        pages=pages,
        producer=producer,
        issues=issues,
        scanned_pages=scanned if ocr else [],
    )


def _scanned(page: PageContent) -> bool:
    # One picture fills the page and no text is drawn on it, not even an invisible layer an
    # earlier OCR left
    box = page.page_box
    area = max(1.0, (box[2] - box[0]) * (box[3] - box[1]))
    covered = any(
        piece.kind == "image"
        and piece.bbox is not None
        and (piece.bbox[2] - piece.bbox[0]) * (piece.bbox[3] - piece.bbox[1]) >= SCAN_SHARE * area
        for piece in page.pieces
    )
    return covered and not any(piece.kind == "text" for piece in page.pieces)
