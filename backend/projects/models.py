import uuid

from django.conf import settings
from django.db import models


class Project(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    # Null only for projects made before accounts existed; `claim_projects` assigns them
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        related_name="projects",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
    )
    name = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]


class ProjectFile(models.Model):
    project = models.ForeignKey(Project, related_name="files", on_delete=models.CASCADE)
    path = models.CharField(max_length=1024)
    size = models.BigIntegerField()
    sha256 = models.CharField(max_length=64)
    uploaded_at = models.DateTimeField(auto_now=True)
    # The version the project's working copy holds, which the next run starts from
    current_version = models.ForeignKey(
        "FileVersion", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering = ["path"]
        constraints = [
            models.UniqueConstraint(
                fields=["project", "path"],
                name="unique_project_file_path",
            )
        ]


class Run(models.Model):
    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        RUNNING = "running", "Running"
        BLOCKED = "blocked", "Blocked"
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"

    class VersionOutcome(models.TextChoices):
        # What a finished run did with the file it was making accessible
        SAVED = "saved", "Saved as the current version"
        SAVED_NOT_CURRENT = "saved_not_current", "Saved, but the file changed during the run"
        UNCHANGED = "unchanged", "Nothing needed changing"
        NOT_SAVED = "not_saved", "Not saved because the result failed a check"

    class Effort(models.TextChoices):
        BASELINE = "baseline", "Baseline"
        LOW = "low", "Low"
        MEDIUM = "medium", "Medium"
        HIGH = "high", "High"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(Project, related_name="runs", on_delete=models.CASCADE)
    status = models.CharField(max_length=16, choices=Status, default=Status.QUEUED)
    effort = models.CharField(max_length=16, choices=Effort)
    main_file = models.CharField(max_length=1024, blank=True)
    seed_weak = models.CharField(max_length=1024, null=True, blank=True)
    model_provider = models.CharField(max_length=32)
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    storage_prefix = models.CharField(max_length=1024, blank=True)
    stop_reason = models.CharField(max_length=64, blank=True)
    a_score = models.FloatField(null=True, blank=True)
    f_score = models.FloatField(null=True, blank=True)
    input_tokens = models.PositiveBigIntegerField(default=0)
    output_tokens = models.PositiveBigIntegerField(default=0)
    cost_usd = models.DecimalField(max_digits=12, decimal_places=6, default=0)
    # What the run was allowed to spend from its owner's usage limit while it ran
    budget_usd = models.DecimalField(max_digits=12, decimal_places=6, default=0)
    error_message = models.TextField(blank=True)
    # Which version of the downloads the run holds, and whether (since when) it is being
    # brought up to date
    outputs_version = models.PositiveIntegerField(default=0)
    refreshing = models.BooleanField(default=False)
    refresh_started_at = models.DateTimeField(null=True, blank=True)
    # Its place in the shared queue: lower for each run its owner already has waiting, so one
    # person's batch takes turns with everyone else's (see projects.queue)
    queue_priority = models.SmallIntegerField(default=0)
    # Asked to stop: a waiting run never starts, a working one finishes with what it has
    stop_requested = models.BooleanField(default=False)
    # Ask the model again for everything instead of reusing earlier answers
    fresh = models.BooleanField(default=False)
    # The file versions the run started from, by path, and what became of its output
    input_versions = models.JSONField(default=dict, blank=True)
    version_outcome = models.CharField(max_length=32, choices=VersionOutcome, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            # Finding a run's place in the queue, and an owner's runs in progress
            models.Index(fields=["status", "queue_priority", "created_at"], name="run_queue"),
        ]


class FileVersion(models.Model):
    # One saved state of a project file. Versions are never removed while the file exists:
    # uploading, making a file accessible and restoring each add a new one. Editing a page in
    # the app adds one too, which keeps taking the saves that follow until a run starts from it
    # or a while has passed, so typing does not fill the history with a version per pause.
    class Source(models.TextChoices):
        UPLOAD = "upload", "Uploaded"
        UPDATE = "update", "Made accessible"
        RESTORE = "restore", "Restored"
        EDIT = "edit", "Edited"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project_file = models.ForeignKey(ProjectFile, related_name="versions", on_delete=models.CASCADE)
    number = models.PositiveIntegerField()
    source = models.CharField(max_length=16, choices=Source)
    run = models.ForeignKey(
        Run, null=True, blank=True, on_delete=models.SET_NULL, related_name="versions"
    )
    restored_from = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    size = models.BigIntegerField()
    sha256 = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-number"]
        constraints = [
            models.UniqueConstraint(
                fields=["project_file", "number"], name="unique_file_version_number"
            )
        ]
