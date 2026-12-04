from django.db.models import Q

from projects.models import Run

# Everyone shares one queue, served by however many workers the server runs. A run's priority
# drops by one for each run its owner already has waiting or working, so when one person starts
# a whole folder at once, the next person's first file goes ahead of that folder's second: turns
# are taken across people, and nobody waits behind someone else's batch.
ACTIVE = (Run.Status.QUEUED, Run.Status.RUNNING)
LOWEST_PRIORITY = -100
# Bringing an older run's downloads up to date takes seconds and someone is looking at it, so it
# goes before any run waiting to start
REFRESH_PRIORITY = 50


def priority_for(owner_id: int | None) -> int:
    # The priority a new run of this owner's should wait with
    if owner_id is None:
        return 0
    active = Run.objects.filter(project__owner_id=owner_id, status__in=ACTIVE).count()
    return max(LOWEST_PRIORITY, -active)


def runs_ahead(run: Run) -> int | None:
    # How many waiting runs, anyone's, start before this one; None once it is not waiting. The
    # order is the queue's own: higher priority first, then first come.
    if run.status != Run.Status.QUEUED:
        return None
    ahead = Q(queue_priority__gt=run.queue_priority) | Q(
        queue_priority=run.queue_priority, created_at__lt=run.created_at
    )
    return Run.objects.filter(status=Run.Status.QUEUED).filter(ahead).count()


def enqueue_run(run: Run) -> None:
    # Hand the run to the workers at its place in the queue
    from projects.tasks import run_pipeline_task

    run_pipeline_task.using(priority=run.queue_priority).enqueue(str(run.id))
