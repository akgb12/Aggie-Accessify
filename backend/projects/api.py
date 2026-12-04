import os
from datetime import timedelta
from pathlib import PurePosixPath
from typing import Annotated
from uuid import UUID

from django.core.files.storage import default_storage
from django.db import transaction
from django.db.models import Count, QuerySet
from django.http import FileResponse, HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from ninja import File, Router, Status, UploadedFile
from ninja.errors import HttpError

from a11y_pipeline.adapters.html.source import decode_page, encode_page
from a11y_pipeline.bundle.mainfile import HTML_SUFFIXES
from accounts.api import session_auth
from accounts.usage import RESERVATION_HOURS, limit_message, remaining_usd
from projects.models import FileVersion, Project, ProjectFile, Run
from projects.queue import ACTIVE, enqueue_run, priority_for, runs_ahead
from projects.schemas import (
    ErrorSchema,
    FileVersionSchema,
    ProjectCreateSchema,
    ProjectSchema,
    ProjectUpdateSchema,
    RunBatchSchema,
    RunCreateSchema,
    RunSchema,
    SourceEditSchema,
    SourceTextSchema,
)
from projects.services import (
    artifact_key,
    build_review,
    delete_project_completely,
    project_preflight,
    project_targets,
    start_refresh_if_outdated,
)
from projects.storage import (
    EditConflictError,
    delete_project_file,
    read_current,
    restore_version,
    save_edit,
    save_missing_slot,
    upload_project_files,
    validate_relative_path,
    version_storage_path,
)

router = Router(auth=session_auth)

# A storage error's own text names folders on the server, so people get this instead
COULD_NOT_SAVE = "The file could not be saved. Try again."
# How much one account can have going at once: projects, and runs waiting or running, so no one
# can fill the queue everyone shares
MAX_PROJECTS = 200
MAX_ACTIVE_RUNS = 25
MAX_LISTED_RUNS = 200


def _owned_project(request, project_id: UUID, queryset: QuerySet[Project] | None = None) -> Project:
    # Someone else's project is a 404, so ids never reveal what exists
    return get_object_or_404(
        Project.objects.all() if queryset is None else queryset,
        id=project_id,
        owner=request.user,
    )


def _owned_run(request, run_id: UUID) -> Run:
    settle_cut_off_runs(request.user)
    return get_object_or_404(Run, id=run_id, project__owner=request.user)


def settle_cut_off_runs(user) -> None:
    # A run whose worker was stopped partway (out of memory, or the server restarting) is never
    # finished by it; past the time any run takes, it is marked failed so the page stops
    # waiting and it no longer counts toward the runs going at once
    cutoff = timezone.now() - timedelta(hours=RESERVATION_HOURS)
    Run.objects.filter(
        project__owner=user, status=Run.Status.RUNNING, started_at__lt=cutoff
    ).update(
        status=Run.Status.FAILED,
        finished_at=timezone.now(),
        stop_reason="cut_off",
        error_message="This run was cut off before it finished. Start it again.",
    )


def _project_payload(project: Project) -> dict[str, object]:
    # Serialize one project and its files, with the version each file is at
    files: list[dict[str, object]] = []
    project_files = (
        ProjectFile.objects.filter(project=project)
        .select_related("current_version")
        .annotate(version_count=Count("versions"))
    )
    for project_file in project_files:
        current = project_file.current_version
        files.append(
            {
                "id": project_file.id,
                "path": project_file.path,
                "size": project_file.size,
                "sha256": project_file.sha256,
                "uploaded_at": project_file.uploaded_at,
                "version": current.number if current is not None else None,
                "versions": project_file.version_count,
            }
        )
    return {
        "id": project.id,
        "name": project.name,
        "created_at": project.created_at,
        "updated_at": project.updated_at,
        "files": files,
    }


def _run_payload(run: Run) -> dict[str, object]:
    # Serialize one pipeline run without task internals
    return {
        "id": run.id,
        "project_id": run.project_id,
        "status": run.status,
        "effort": run.effort,
        "main_file": run.main_file,
        "seed_weak": run.seed_weak,
        "model_provider": run.model_provider,
        "created_at": run.created_at,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
        "storage_prefix": run.storage_prefix,
        "stop_reason": run.stop_reason,
        "a_score": run.a_score,
        "f_score": run.f_score,
        "input_tokens": run.input_tokens,
        "output_tokens": run.output_tokens,
        "cost_usd": run.cost_usd,
        "error_message": run.error_message,
        "queue_position": runs_ahead(run),
        "stop_requested": run.stop_requested,
        **_run_versions(run),
    }


def _run_versions(run: Run) -> dict[str, object]:
    # Which version of its file the run started from, and the version its result became
    started = run.input_versions.get(run.main_file)
    input_version = (
        FileVersion.objects.filter(id=started).values_list("number", flat=True).first()
        if started
        else None
    )
    output_version = (
        FileVersion.objects.filter(run=run, project_file__path=run.main_file)
        .values_list("number", flat=True)
        .first()
    )
    return {
        "input_version": input_version,
        "output_version": output_version,
        "version_outcome": run.version_outcome,
    }


def _version_payload(version: FileVersion) -> dict[str, object]:
    run = version.run
    return {
        "id": version.id,
        "number": version.number,
        "source": version.source,
        "created_at": version.created_at,
        "size": version.size,
        "current": version.project_file.current_version_id == version.id,
        "run_id": run.id if run is not None else None,
        "run_effort": run.effort if run is not None else None,
        "run_a_score": run.a_score if run is not None else None,
        "restored_from": version.restored_from.number if version.restored_from else None,
    }


def _owned_version(request, project_id: UUID, version_id: UUID) -> FileVersion:
    return get_object_or_404(
        FileVersion.objects.select_related("project_file", "run", "restored_from"),
        id=version_id,
        project_file__project_id=project_id,
        project_file__project__owner=request.user,
    )


@router.post("/projects", response={201: ProjectSchema, 400: ErrorSchema})
def create_project(request, payload: ProjectCreateSchema):
    # Create a named source project
    if Project.objects.filter(owner=request.user).count() >= MAX_PROJECTS:
        raise HttpError(
            400, f"An account can have up to {MAX_PROJECTS} projects. Delete one to make another."
        )
    project = Project.objects.create(owner=request.user, name=payload.name.strip())
    return Status(201, _project_payload(project))


@router.get("/projects", response=list[ProjectSchema])
def list_projects(request):
    # List projects with their current files
    values: list[dict[str, object]] = []
    for project in Project.objects.filter(owner=request.user).prefetch_related("files"):
        values.append(_project_payload(project))
    return values


@router.get("/projects/{project_id}", response={200: ProjectSchema, 404: ErrorSchema})
def get_project(request, project_id: UUID):
    # Return one project and its uploaded files
    project = _owned_project(request, project_id, Project.objects.prefetch_related("files"))
    return _project_payload(project)


@router.patch("/projects/{project_id}", response={200: ProjectSchema, 404: ErrorSchema})
def update_project(request, project_id: UUID, payload: ProjectUpdateSchema):
    # Rename one existing project
    project = _owned_project(request, project_id)
    project.name = payload.name.strip()
    project.save(update_fields=["name", "updated_at"])
    return _project_payload(project)


@router.delete("/projects/{project_id}", response={204: None, 404: ErrorSchema})
def delete_project(request, project_id: UUID):
    # Delete one project and its stored files
    project = _owned_project(request, project_id, Project.objects.prefetch_related("files", "runs"))
    delete_project_completely(project)
    return HttpResponse(status=204)


@router.post(
    "/projects/{project_id}/upload",
    response={200: ProjectSchema, 400: ErrorSchema, 404: ErrorSchema},
)
def upload_project(
    request,
    project_id: UUID,
    files: Annotated[list[UploadedFile], File(...)],
):
    # Upload a safe zip or multiple individual files
    project = _owned_project(request, project_id)
    try:
        upload_project_files(project, files)
    except ValueError as error:
        raise HttpError(400, str(error)) from error
    except OSError as error:
        raise HttpError(400, COULD_NOT_SAVE) from error
    return _project_payload(project)


@router.put(
    "/projects/{project_id}/files/{path:path}",
    response={200: ProjectSchema, 400: ErrorSchema, 404: ErrorSchema},
)
def put_project_file(
    request,
    project_id: UUID,
    path: str,
    file: Annotated[UploadedFile, File(...)],
):
    # Fill one explicit missing file slot
    project = _owned_project(request, project_id)
    try:
        save_missing_slot(project, path, file)
    except ValueError as error:
        raise HttpError(400, str(error)) from error
    except OSError as error:
        raise HttpError(400, COULD_NOT_SAVE) from error
    return _project_payload(project)


@router.delete(
    "/projects/{project_id}/files/{path:path}",
    response={200: ProjectSchema, 400: ErrorSchema, 404: ErrorSchema},
)
def remove_project_file(request, project_id: UUID, path: str):
    # Remove one uploaded file from a project
    project = _owned_project(request, project_id)
    try:
        removed = delete_project_file(project, path)
    except ValueError as error:
        raise HttpError(400, str(error)) from error
    if not removed:
        raise HttpError(404, "File was not found in this project")
    return _project_payload(Project.objects.prefetch_related("files").get(id=project.id))


@router.get(
    "/projects/{project_id}/versions",
    response={200: list[FileVersionSchema], 404: ErrorSchema},
)
def list_versions(request, project_id: UUID, path: str):
    # Every version of one file, newest first
    project = _owned_project(request, project_id)
    project_file = get_object_or_404(ProjectFile, project=project, path=path)
    versions = project_file.versions.select_related("project_file", "run", "restored_from")
    return [_version_payload(version) for version in versions]


@router.get("/projects/{project_id}/versions/{version_id}/download")
def download_version(request, project_id: UUID, version_id: UUID):
    # Download one saved version of a file under its own name, marked with its number
    version = _owned_version(request, project_id, version_id)
    path = PurePosixPath(version.project_file.path)
    name = f"{path.stem} (version {version.number}){path.suffix}"
    key = version_storage_path(project_id, version.id)
    return FileResponse(default_storage.open(key, "rb"), as_attachment=True, filename=name)


@router.post(
    "/projects/{project_id}/versions/{version_id}/restore",
    response={200: list[FileVersionSchema], 404: ErrorSchema},
)
def restore_file_version(request, project_id: UUID, version_id: UUID):
    # Make an earlier version current again; it is added as the newest version
    version = _owned_version(request, project_id, version_id)
    restore_version(version)
    versions = version.project_file.versions.select_related("project_file", "run", "restored_from")
    return [_version_payload(item) for item in versions]


# Files that can be opened and changed in the app's own editor
EDITABLE_SUFFIXES = HTML_SUFFIXES
MAX_EDIT_BYTES = 5_000_000


def _editable_file(request, project_id: UUID, path: str) -> ProjectFile:
    project = _owned_project(request, project_id)
    try:
        validate_relative_path(path)
    except ValueError as error:
        raise HttpError(400, str(error)) from error
    if not path.lower().endswith(EDITABLE_SUFFIXES):
        raise HttpError(400, "Only web pages (.html) can be edited here")
    return get_object_or_404(ProjectFile, project=project, path=path)


@router.get(
    "/projects/{project_id}/source",
    response={200: SourceTextSchema, 400: ErrorSchema, 404: ErrorSchema},
)
def read_source(request, project_id: UUID, path: str):
    # The current text of a web page, to edit in the app
    project_file = _editable_file(request, project_id, path)
    version, content = read_current(project_file)
    decoded = decode_page(content)
    if decoded is None:
        raise HttpError(400, "This file is not text, so it cannot be edited here")
    return {
        "path": project_file.path,
        "text": decoded.text,
        "version_id": version.id,
        "number": version.number,
    }


@router.put(
    "/projects/{project_id}/source",
    response={200: FileVersionSchema, 400: ErrorSchema, 404: ErrorSchema, 409: ErrorSchema},
)
def save_source(request, project_id: UUID, payload: SourceEditSchema):
    # Save an edited web page in the encoding it was saved in; typing on keeps saving into the
    # same edited version for a while, so the history holds versions worth going back to
    project_file = _editable_file(request, project_id, payload.path)
    _, current = read_current(project_file)
    decoded = decode_page(current)
    content = encode_page(payload.text, decoded.encoding if decoded is not None else "utf-8")
    if len(content) > MAX_EDIT_BYTES:
        raise HttpError(400, "The page is over 5 MB; split it into parts")
    try:
        version = save_edit(project_file, content, payload.base_version_id)
    except EditConflictError as error:
        raise HttpError(409, str(error)) from error
    version = FileVersion.objects.select_related("project_file", "run", "restored_from").get(
        id=version.id
    )
    return _version_payload(version)


@router.get(
    "/projects/{project_id}/preflight",
    response={200: dict, 400: ErrorSchema, 404: ErrorSchema},
)
def preflight_project(request, project_id: UUID, main_file: str | None = None):
    # Return main file and dependency readiness
    project = _owned_project(request, project_id)
    try:
        if main_file is not None:
            validate_relative_path(main_file)
        return project_preflight(project, main_file)
    except ValueError as error:
        raise HttpError(400, str(error)) from error
    except OSError as error:
        raise HttpError(400, "The project's files could not be read. Try again.") from error


@router.get(
    "/projects/{project_id}/runs",
    response={200: list[RunSchema], 404: ErrorSchema},
)
def list_runs(request, project_id: UUID):
    # List one project's runs, newest first; the oldest drop off past a few hundred, so the
    # answer stays quick however long a project is used
    project = _owned_project(request, project_id)
    settle_cut_off_runs(request.user)
    return [_run_payload(run) for run in project.runs.all()[:MAX_LISTED_RUNS]]


@router.get("/projects/{project_id}/targets", response={200: dict, 404: ErrorSchema})
def list_targets(request, project_id: UUID):
    # List the decks, documents and Beamer files in a project that can be made accessible
    project = _owned_project(request, project_id)
    return {"candidates": project_targets(project)}


@router.post(
    "/projects/{project_id}/runs",
    response={202: RunSchema, 400: ErrorSchema, 403: ErrorSchema, 404: ErrorSchema},
)
def create_run(request, project_id: UUID, payload: RunCreateSchema):
    # Queue one accessibility remediation run
    project = _owned_project(request, project_id)
    _require_usage_left(request)
    _require_room_in_queue(request, 1)
    if payload.main_file is not None:
        try:
            validate_relative_path(payload.main_file)
        except ValueError as error:
            raise HttpError(400, str(error)) from error
    run = _queue_run(
        project, payload.effort, payload.main_file or "", payload.seed_weak, payload.fresh
    )
    return Status(202, _run_payload(run))


@router.post(
    "/projects/{project_id}/runs/all",
    response={202: list[RunSchema], 400: ErrorSchema, 403: ErrorSchema, 404: ErrorSchema},
)
def create_runs_for_all(request, project_id: UUID, payload: RunBatchSchema):
    # Queue one run for every deck, document and Beamer source in the project
    project = _owned_project(request, project_id)
    _require_usage_left(request)
    targets = project_targets(project)
    if not targets:
        raise HttpError(400, "This project has nothing to make accessible yet.")
    _require_room_in_queue(request, len(targets))
    runs = [_queue_run(project, payload.effort, target, None, payload.fresh) for target in targets]
    return Status(202, [_run_payload(run) for run in runs])


def _require_usage_left(request) -> None:
    # The usage limit is a hard cap: an account that has reached it starts no more runs
    if remaining_usd(request.user) <= 0:
        raise HttpError(403, limit_message(request.user))


def _require_room_in_queue(request, adding: int) -> None:
    settle_cut_off_runs(request.user)
    active = Run.objects.filter(
        project__owner=request.user, status__in=[Run.Status.QUEUED, Run.Status.RUNNING]
    ).count()
    if active + adding > MAX_ACTIVE_RUNS:
        raise HttpError(
            429,
            f"You can have up to {MAX_ACTIVE_RUNS} files being made accessible at once. "
            "Start more when some have finished.",
        )


def _queue_run(
    project: Project, effort: str, main_file: str, seed_weak: str | None, fresh: bool
) -> Run:
    # One run per file at a time: starting a file that is already waiting or being worked on (a
    # double click, a second tab, Start all beside a single start) follows that run instead of
    # paying for the same work twice
    provider = os.getenv("MODEL_PROVIDER", "fake").strip().lower() or "fake"
    with transaction.atomic():
        # Locking the project makes starts of its files take turns here
        Project.objects.select_for_update().filter(pk=project.pk).first()
        existing = Run.objects.filter(
            project=project, main_file=main_file, status__in=ACTIVE
        ).first()
        if existing is not None:
            return existing
        run = Run(
            project=project,
            effort=effort,
            main_file=main_file,
            seed_weak=seed_weak,
            model_provider=provider,
            fresh=fresh,
            queue_priority=priority_for(project.owner_id),
        )
        run.storage_prefix = f"runs/{run.id}"
        run.save()
    enqueue_run(run)
    run.refresh_from_db()
    return run


@router.post("/runs/{run_id}/stop", response={200: RunSchema, 404: ErrorSchema, 409: ErrorSchema})
def stop_run(request, run_id: UUID):
    # A waiting run is taken out of the queue; a working one stops calling the model and
    # finishes with what it has done, which is kept and paid for as usual
    run = _owned_run(request, run_id)
    with transaction.atomic():
        run = Run.objects.select_for_update().get(pk=run.pk)
        if run.status == Run.Status.QUEUED:
            run.status = Run.Status.FAILED
            run.finished_at = timezone.now()
            run.stop_reason = "stopped"
            run.error_message = "Stopped before it started."
            run.stop_requested = True
            run.save(
                update_fields=[
                    "status",
                    "finished_at",
                    "stop_reason",
                    "error_message",
                    "stop_requested",
                ]
            )
        elif run.status == Run.Status.RUNNING:
            run.stop_requested = True
            run.save(update_fields=["stop_requested"])
        else:
            raise HttpError(409, "This run has already finished.")
    return _run_payload(run)


@router.get("/runs/{run_id}", response={200: RunSchema, 404: ErrorSchema})
def get_run(request, run_id: UUID):
    # Return run status and summary values
    run = _owned_run(request, run_id)
    return _run_payload(run)


@router.get("/runs/{run_id}/review", response={200: dict, 404: ErrorSchema, 409: ErrorSchema})
def get_run_review(request, run_id: UUID):
    # Return review data for one successful run
    run = _owned_run(request, run_id)
    if run.status != Run.Status.SUCCEEDED:
        raise HttpError(409, "Review is available after a run succeeds")
    refreshing = start_refresh_if_outdated(run)
    try:
        review = build_review(run)
    except (OSError, ValueError) as error:
        raise HttpError(404, "Review artifacts are unavailable") from error
    review["refreshing"] = refreshing
    return review


@router.get("/runs/{run_id}/artifact/{path:relpath}")
def download_artifact(request, run_id: UUID, relpath: str):
    # Download one approved artifact from a completed run
    run = _owned_run(request, run_id)
    try:
        key = artifact_key(run, relpath)
    except ValueError as error:
        raise HttpError(400, str(error)) from error
    except FileNotFoundError as error:
        raise HttpError(404, "Artifact was not found") from error
    name = PurePosixPath(key).name
    inline = key.endswith(".png")
    response = FileResponse(
        default_storage.open(key, "rb"), as_attachment=not inline, filename=name
    )
    # A picture asked for at its current address (see run_image_url) stays the same, so the
    # browser keeps it instead of fetching it on every visit
    if inline and request.GET.get("v") == str(run.outputs_version):
        response["Cache-Control"] = "private, max-age=31536000, immutable"
    return response
