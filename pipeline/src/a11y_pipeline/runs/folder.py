import difflib
import json
import re
import shutil
import subprocess
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import pikepdf

from a11y_pipeline.adapters import get_adapter
from a11y_pipeline.adapters.pdf.fonts import add_unicode_maps
from a11y_pipeline.analysis.layout_review import agreement_statistics
from a11y_pipeline.capabilities.document_outline import OUTLINE_PROMPT_VERSION
from a11y_pipeline.capabilities.figure_description import DOCUMENT_PROMPT_VERSION, PROMPT_VERSION
from a11y_pipeline.capabilities.layout_review import REVIEW_PROMPT_VERSION
from a11y_pipeline.capabilities.quote_check import (
    QUOTE_DOCUMENT_PROMPT_VERSION,
    QUOTE_PROMPT_VERSION,
)
from a11y_pipeline.capabilities.slide_title import TITLE_PROMPT_VERSION
from a11y_pipeline.capabilities.text_inventory import INVENTORY_PROMPT_VERSION
from a11y_pipeline.config import Settings
from a11y_pipeline.evaluation.pdf_checks import check_pdf
from a11y_pipeline.ir.models import Candidate, Issue
from a11y_pipeline.ir.serialize import write_document
from a11y_pipeline.models.client import ModelClient
from a11y_pipeline.orchestration.effort import Effort
from a11y_pipeline.orchestration.graph import run_pipeline
from a11y_pipeline.orchestration.state import RunState
from a11y_pipeline.render.pages import page_size_points, render_pages
from a11y_pipeline.render.pixeldiff import compare_pdf_pixels, visual_change_issues
from a11y_pipeline.render.visibility import element_visible_pages
from a11y_pipeline.report.html import write_html_report
from a11y_pipeline.report.stats import ReportStats, build_report_stats
from a11y_pipeline.runs.known_descriptions import KnownDescriptions
from a11y_pipeline.runs.manifest import build_manifest, write_manifest
from a11y_pipeline.runs.outputs import OUTPUTS_VERSION, write_office_outputs
from a11y_pipeline.synthesis.tagger import tag_pdf

RUN_ID_PATTERN = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{8}$")

# Formats returned as the updated file itself plus a tagged PDF made from it
# Formats whose run returns the updated file itself, with its pages rendered from the original
OFFICE_ADAPTERS = {"pptx", "docx", "pdf", "markdown", "text", "html"}


@dataclass(frozen=True)
class RunFolder:
    root: Path

    @property
    def run_id(self) -> str:
        # Return the timestamped run identifier
        return self.root.name

    @property
    def manifest_path(self) -> Path:
        # Return the manifest output path
        return self.root / "manifest.json"

    @property
    def telemetry_path(self) -> Path:
        # Return the telemetry output path
        return self.root / "telemetry.jsonl"

    @property
    def output_dir(self) -> Path:
        # Return the final output directory
        return self.root / "output"

    @property
    def report_path(self) -> Path:
        # Return the HTML report output path
        return self.root / "report.html"


@dataclass(frozen=True)
class CompletedRun:
    folder: RunFolder
    state: RunState
    stats: ReportStats


# Sharp enough to fill a large preview pane without looking soft
PAGE_IMAGE_DPI = 200
THUMBNAIL_DPI = 40


class RunBlockedError(RuntimeError):
    def __init__(self, folder: RunFolder, state: RunState) -> None:
        # Preserve blocked run details for the command line
        super().__init__("Preflight blocked the run")
        self.folder = folder
        self.state = state


def create_run_folder(
    output_root: Path,
    *,
    timestamp: datetime | None = None,
    short_id: str | None = None,
) -> RunFolder:
    # Create the complete fixed run directory layout
    moment = timestamp or datetime.now().astimezone()
    identifier = short_id or uuid4().hex[:8]
    run_id = moment.strftime("%Y%m%d-%H%M%S") + "-" + identifier
    if RUN_ID_PATTERN.fullmatch(run_id) is None:
        raise ValueError("Run identifier must use timestamp and eight lowercase hex characters")
    root = output_root.expanduser().resolve() / run_id
    root.mkdir(parents=True, exist_ok=False)
    directories = [
        root / "candidates",
        root / "work",
        root / "pages",
        root / "crops",
        root / "output",
    ]
    for directory in directories:
        directory.mkdir()
    return RunFolder(root=root)


def write_run_snapshots(folder: RunFolder, state: RunState) -> None:
    # Write stable base candidate and final snapshots
    if state.base_ir is None:
        raise ValueError("A completed run must have a base IR")
    if state.final_ir is None:
        raise ValueError("A completed run must have a final IR")
    write_document(state.base_ir, folder.root / "ir_base.json")
    write_document(state.final_ir, folder.root / "ir_final.json")
    for candidate in state.candidates:
        path = folder.root / "candidates" / f"{candidate.candidate_id}.json"
        payload = candidate.model_dump(mode="json")
        text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        path.write_text(text, encoding="utf-8")


def archive_project(project_root: Path, output_path: Path) -> Path:
    # Create a stable source project zip
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        files: list[Path] = []
        for path in project_root.rglob("*"):
            if path.is_file():
                files.append(path)
        files.sort()
        for path in files:
            relative = path.relative_to(project_root).as_posix()
            archive.write(path, relative)
    return output_path


def run_to_folder(
    input_path: Path,
    model_client: ModelClient,
    settings: Settings,
    *,
    effort: Effort = "medium",
    main_file: str | None = None,
    seed_weak_element_id: str | None = None,
    output_root: Path | None = None,
    max_cost_usd: float | None = None,
    known_descriptions: KnownDescriptions | None = None,
) -> CompletedRun:
    # Run the complete deterministic pipeline and materialize outputs
    destination = output_root or settings.runs_dir
    folder = create_run_folder(destination)
    folder.telemetry_path.touch()
    state = run_pipeline(
        model_client=model_client,
        effort=effort,
        settings=settings,
        run_id=folder.run_id,
        telemetry_path=folder.telemetry_path,
        input_path=input_path,
        main_file=main_file,
        seed_weak_element_id=seed_weak_element_id,
        max_cost_usd=max_cost_usd,
        known_descriptions=known_descriptions,
    )
    if state.blocked or state.bundle is None or state.final_ir is None:
        if state.bundle is not None:
            manifest = build_manifest(
                state,
                state.bundle,
                input_path,
                [PROMPT_VERSION],
            )
            write_manifest(folder.manifest_path, manifest)
        raise RunBlockedError(folder, state)
    return _materialize_completed_run(folder, state, input_path)


def _materialize_completed_run(
    folder: RunFolder,
    state: RunState,
    input_path: Path,
) -> CompletedRun:
    # Build tagged PDF source archive snapshots report and manifest
    if state.bundle is None or state.final_ir is None:
        raise ValueError("Completed run state is missing its bundle or final IR")
    if state.adapter_name in OFFICE_ADAPTERS:
        return _materialize_office_run(folder, state, input_path)
    if state.original_pdf is None or state.marked_pdf is None:
        raise ValueError("Completed run state is missing compiled PDFs")
    adapter = get_adapter(state.adapter_name)
    tagged_path = folder.output_dir / "tagged.pdf"
    tagging = tag_pdf(state.marked_pdf, state.final_ir, tagged_path)
    pdf_checks = check_pdf(tagged_path, state.final_ir)
    tagged_pixels = compare_pdf_pixels(state.original_pdf, tagged_path)
    output_issues = list(tagging.issues)
    output_issues.extend(pdf_checks.issues)
    output_issues.extend(visual_change_issues(state.final_ir, tagged_pixels))
    written = adapter.write_back(
        state.bundle,
        state.final_ir,
        folder.output_dir / "updated_project",
        folder.output_dir / "changes.diff",
        folder.root / "work" / "updated_verify",
        state.original_pdf,
        state.config.compile_timeout_seconds,
    )
    output_issues.extend(written.issues)
    archive_project(
        written.project_root,
        folder.output_dir / "updated_project.zip",
    )
    page_images = render_pages(tagged_path, folder.root / "pages", dpi=PAGE_IMAGE_DPI)
    thumbnails = render_pages(tagged_path, folder.root / "thumbs", dpi=THUMBNAIL_DPI)
    page_sizes = page_size_points(tagged_path)
    for element in state.final_ir.elements.values():
        visible = element_visible_pages(element, page_images, page_sizes)
        if visible is not None:
            element.attrs["visible_pages"] = visible
    selected = _selected_candidate(state)
    combined_issues = _combined_issues(state, selected, output_issues)
    state.issues = combined_issues
    state.final_ir.issues = combined_issues
    stats = build_report_stats(
        state.final_ir,
        selected,
        folder.telemetry_path,
        state.stop_reason or "unknown",
        pdf_checks=pdf_checks,
        pixel_check=tagged_pixels,
        text_similarity=_pdf_text_similarity(state.original_pdf, tagged_path),
        issues=combined_issues,
    )
    write_run_snapshots(folder, state)
    _write_operations(folder, tagging.operations, written.operations)
    write_html_report(
        folder.report_path,
        folder.root,
        state.final_ir,
        state.candidates,
        state.selected_candidate_id,
        combined_issues,
        stats,
        page_images,
        tagged_path,
    )
    manifest = build_manifest(
        state,
        state.bundle,
        input_path,
        [PROMPT_VERSION],
        _page_records(tagged_path, page_images, thumbnails, folder.root),
    )
    manifest["outputs_version"] = OUTPUTS_VERSION
    write_manifest(folder.manifest_path, manifest)
    return CompletedRun(folder=folder, state=state, stats=stats)


def _materialize_office_run(folder: RunFolder, state: RunState, input_path: Path) -> CompletedRun:
    # A PowerPoint or Word run returns the updated file and a tagged PDF made from it
    if state.bundle is None or state.final_ir is None:
        raise ValueError("Completed run state is missing its bundle or final IR")
    adapter = get_adapter(state.adapter_name)
    written = adapter.write_back(
        state.bundle,
        state.final_ir,
        folder.output_dir / "updated_project",
        folder.output_dir / "changes.diff",
        folder.root / "work" / "updated_verify",
        state.original_pdf,
        state.config.compile_timeout_seconds,
    )
    updated = written.project_root / state.bundle.main_file
    shutil.copy2(updated, folder.output_dir / f"updated{updated.suffix.lower()}")
    archive_project(written.project_root, folder.output_dir / "updated_project.zip")
    outputs, pdf_issues = write_office_outputs(folder.output_dir)
    pages: list[dict[str, Any]] = []
    page_images: list[Path] = []
    if state.original_pdf is not None:
        page_images = render_pages(state.original_pdf, folder.root / "pages", dpi=PAGE_IMAGE_DPI)
        thumbnails = render_pages(state.original_pdf, folder.root / "thumbs", dpi=THUMBNAIL_DPI)
        pages = _page_records(state.original_pdf, page_images, thumbnails, folder.root)
    _save_figure_images(folder, state)
    for element in state.final_ir.elements.values():
        element.attrs["visible_pages"] = list(element.render.pages)
    selected = _selected_candidate(state)
    combined_issues = _combined_issues(state, selected, [*written.issues, *pdf_issues])
    state.issues = combined_issues
    state.final_ir.issues = combined_issues
    pdf_checks = None
    text_similarity = 100.0 if written.pixel_check.identical else 0.0
    if state.adapter_name == "pdf" and state.original_pdf is not None:
        # A PDF's update is itself a tagged PDF, so it is checked as one
        pdf_checks = check_pdf(updated, None)
        text_similarity = _pdf_text_similarity(_mapped_copy(state.original_pdf), updated)
    stats = build_report_stats(
        state.final_ir,
        selected,
        folder.telemetry_path,
        state.stop_reason or "unknown",
        pdf_checks=pdf_checks,
        pixel_check=written.pixel_check,
        text_similarity=text_similarity,
        issues=combined_issues,
    )
    write_run_snapshots(folder, state)
    _write_operations(folder, [], written.operations)
    manifest = build_manifest(
        state,
        state.bundle,
        input_path,
        [
            PROMPT_VERSION,
            DOCUMENT_PROMPT_VERSION,
            TITLE_PROMPT_VERSION,
            INVENTORY_PROMPT_VERSION,
            QUOTE_PROMPT_VERSION,
            QUOTE_DOCUMENT_PROMPT_VERSION,
            OUTLINE_PROMPT_VERSION,
            REVIEW_PROMPT_VERSION,
        ],
        pages,
    )
    manifest["outputs"] = outputs
    if state.adapter_name == "pdf":
        # How often the layout rules and the vision review agreed, for this run
        manifest["layout_review"] = agreement_statistics(state.final_ir)
    manifest["outputs_version"] = OUTPUTS_VERSION
    write_manifest(folder.manifest_path, manifest)
    return CompletedRun(folder=folder, state=state, stats=stats)


def _save_figure_images(folder: RunFolder, state: RunState) -> None:
    # Keep the picture each description was written for, so a reviewer can see both together
    if state.final_ir is None:
        return
    figures = folder.root / "figures"
    figures.mkdir(exist_ok=True)
    for element_id, capability_input in state.figure_inputs.items():
        element = state.final_ir.elements.get(element_id)
        if element is None:
            continue
        name = f"{element_id.replace('/', '-')}.png"
        (figures / name).write_bytes(capability_input.image_png)
        element.attrs["image"] = f"figures/{name}"


def _page_records(
    tagged_path: Path,
    images: list[Path],
    thumbnails: list[Path],
    root: Path,
) -> list[dict[str, Any]]:
    # Pair each rendered page image and thumbnail with its size in PDF points
    records: list[dict[str, Any]] = []
    for index, (width, height) in enumerate(page_size_points(tagged_path)):
        records.append(
            {
                "number": index + 1,
                "image": images[index].relative_to(root).as_posix(),
                "thumb": thumbnails[index].relative_to(root).as_posix(),
                "width_points": width,
                "height_points": height,
            }
        )
    return records


def _selected_candidate(state: RunState) -> Candidate:
    # Return the selected candidate from completed state
    for candidate in state.candidates:
        if candidate.candidate_id == state.selected_candidate_id:
            return candidate
    raise ValueError("Completed run has no selected candidate")


def _combined_issues(
    state: RunState,
    selected: Candidate,
    output_issues: list[Issue],
) -> list[Issue]:
    # Combine and deduplicate findings from every pipeline phase
    values: list[Issue] = []
    values.extend(state.issues)
    values.extend(selected.issues)
    values.extend(selected.vetoes)
    values.extend(output_issues)
    unique: list[Issue] = []
    seen: set[str] = set()
    for issue in values:
        key = issue.model_dump_json(exclude_none=False)
        if key in seen:
            continue
        seen.add(key)
        unique.append(issue)
    return unique


def _write_operations(
    folder: RunFolder,
    tagging_operations: list[object],
    writing_operations: list[object],
) -> Path:
    # Record deterministic synthesis operations
    records: list[object] = []
    for operation in tagging_operations:
        records.append(operation.model_dump(mode="json"))
    for operation in writing_operations:
        records.append(operation.model_dump(mode="json"))
    path = folder.output_dir / "operations.json"
    path.write_text(
        json.dumps(records, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return path


def _mapped_copy(original_pdf: Path) -> Path:
    # The original with the same font maps the update adds, so text a map now reads correctly
    # (a summation sign rather than an "X") is not counted as changed
    mapped = original_pdf.with_name(f"{original_pdf.stem}_mapped.pdf")
    with pikepdf.open(original_pdf) as pdf:
        add_unicode_maps(pdf)
        pdf.save(mapped)
    return mapped


def _pdf_text_similarity(original_pdf: Path, tagged_pdf: Path) -> float:
    # Compare normalized extracted text from original and tagged PDFs
    original = _extract_pdf_text(original_pdf)
    tagged = _extract_pdf_text(tagged_pdf)
    return difflib.SequenceMatcher(None, original, tagged).ratio() * 100.0


def _extract_pdf_text(path: Path) -> str:
    # Extract normalized page text with poppler
    try:
        completed = subprocess.run(
            ["pdftotext", "-layout", str(path), "-"],
            capture_output=True,
            check=False,
            text=True,
            timeout=300,
        )
    except subprocess.TimeoutExpired as error:
        raise RuntimeError("pdftotext took too long") from error
    if completed.returncode != 0:
        detail = completed.stderr.strip() or "pdftotext failed"
        raise RuntimeError(detail)
    return " ".join(completed.stdout.split())
