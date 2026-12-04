import json
import threading
from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import Client
from django.utils import timezone

from accounts.models import User
from accounts.usage import RunNotWaiting, reserve_run_budget
from projects import api as projects_api
from projects import services, tasks
from projects.models import FileVersion, Project, ProjectFile, Run
from projects.queue import priority_for, runs_ahead
from projects.storage import save_project_file


@pytest.fixture
def held_queue(monkeypatch) -> list[Run]:
    # Runs are queued but no worker picks them up, so their places can be looked at
    queued: list[Run] = []
    monkeypatch.setattr(projects_api, "enqueue_run", queued.append)
    return queued


def _start(client: Client, project: Project, main_file: str, effort: str = "low"):
    return client.post(
        f"/api/projects/{project.id}/runs",
        data=json.dumps({"effort": effort, "main_file": main_file}),
        content_type="application/json",
    )


def _person(username: str) -> tuple[User, Client, Project]:
    person = User.objects.create_user(username, "correct-horse-battery")
    signed_in = Client()
    signed_in.force_login(person)
    return person, signed_in, Project.objects.create(owner=person, name="P")


@pytest.mark.django_db
def test_people_take_turns_in_the_queue(held_queue: list[Run]) -> None:
    _, alice, alices = _person("alice")
    _, bob, bobs = _person("bob")
    for name in ("a.pptx", "b.pptx", "c.pptx"):
        assert _start(alice, alices, name).status_code == 202
    bobs_run = _start(bob, bobs, "deck.pptx").json()
    # Bob's first file waits only for Alice's first, not for her whole batch
    assert bobs_run["queue_position"] == 1
    order = sorted(
        Run.objects.filter(status=Run.Status.QUEUED),
        key=lambda run: (-run.queue_priority, run.created_at),
    )
    assert [run.main_file for run in order] == ["a.pptx", "deck.pptx", "b.pptx", "c.pptx"]
    assert [runs_ahead(run) for run in order] == [0, 1, 2, 3]


@pytest.mark.django_db
def test_starting_a_file_twice_follows_the_run_already_going(
    client: Client, user: User, held_queue: list[Run]
) -> None:
    project = Project.objects.create(owner=user, name="P")
    first = _start(client, project, "deck.pptx").json()
    again = _start(client, project, "deck.pptx", effort="high").json()
    assert again["id"] == first["id"]
    assert len(held_queue) == 1
    assert _start(client, project, "other.pptx").json()["id"] != first["id"]


@pytest.mark.django_db
def test_a_waiting_run_can_be_stopped_and_never_starts(
    client: Client, user: User, held_queue: list[Run]
) -> None:
    project = Project.objects.create(owner=user, name="P")
    run = _start(client, project, "deck.pptx").json()
    stopped = client.post(f"/api/runs/{run['id']}/stop").json()
    assert stopped["status"] == "failed"
    assert stopped["stop_reason"] == "stopped"
    assert stopped["queue_position"] is None
    # The worker reaching it later leaves it alone
    tasks.run_pipeline_task.call(run["id"])
    assert Run.objects.get(id=run["id"]).started_at is None
    assert client.post(f"/api/runs/{run['id']}/stop").status_code == 409


@pytest.mark.django_db
def test_a_working_run_asked_to_stop_makes_no_more_model_calls(client: Client, user: User) -> None:
    project = Project.objects.create(owner=user, name="P")
    run = Run.objects.create(
        project=project, effort="low", model_provider="fake", status=Run.Status.RUNNING
    )
    response = client.post(f"/api/runs/{run.id}/stop")
    assert response.json()["status"] == "running"
    assert response.json()["stop_requested"] is True

    class Answering:
        calls = 0

        def complete_structured(self, request):
            self.calls += 1

    model = Answering()
    meter = tasks._SpendMeter(model)
    meter.stop.set()
    with pytest.raises(tasks.RunStopped):
        meter.complete_structured(None)
    assert model.calls == 0


@pytest.mark.django_db
def test_two_workers_never_start_the_same_run(user: User) -> None:
    project = Project.objects.create(owner=user, name="P")
    run = Run.objects.create(project=project, effort="low", model_provider="fake")
    assert reserve_run_budget(run, Decimal("1.00")) is not None
    with pytest.raises(RunNotWaiting):
        reserve_run_budget(Run.objects.get(pk=run.pk), Decimal("1.00"))


@pytest.mark.django_db
def test_a_run_whose_project_was_deleted_is_skipped(user: User) -> None:
    project = Project.objects.create(owner=user, name="P")
    run = Run.objects.create(project=project, effort="low", model_provider="fake")
    run_id = str(run.id)
    project.delete()
    assert tasks.run_pipeline_task.call(run_id) == run_id


@pytest.mark.django_db
def test_an_update_cut_off_partway_is_started_again(user: User, monkeypatch) -> None:
    started: list[str] = []

    class Recorder:
        def using(self, **options):
            return self

        def enqueue(self, run_id):
            started.append(run_id)

    monkeypatch.setattr(services, "refresh_run_outputs_task", Recorder())
    project = Project.objects.create(owner=user, name="P")
    run = Run.objects.create(
        project=project, effort="low", model_provider="fake", status=Run.Status.SUCCEEDED
    )
    assert services.start_refresh_if_outdated(run)
    # Opened again (another tab) while it updates: not started a second time
    services.start_refresh_if_outdated(Run.objects.get(pk=run.pk))
    assert len(started) == 1
    Run.objects.filter(pk=run.pk).update(refresh_started_at=timezone.now() - timedelta(hours=1))
    services.start_refresh_if_outdated(Run.objects.get(pk=run.pk))
    assert len(started) == 2


def _at_once(count: int, work) -> list[object]:
    # Run work(i) in several threads released together, each with its own database connection
    barrier = threading.Barrier(count)
    results: list[object] = [None] * count

    def body(index: int) -> None:
        try:
            barrier.wait()
            results[index] = work(index)
        except Exception as error:
            results[index] = error
        finally:
            connection.close()

    threads = [threading.Thread(target=body, args=(index,)) for index in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    return results


@pytest.mark.django_db(transaction=True)
def test_simultaneous_starts_of_one_file_make_one_run(monkeypatch) -> None:
    monkeypatch.setattr(projects_api, "enqueue_run", lambda run: None)
    person = User.objects.create_user("tester", "correct-horse-battery")
    project = Project.objects.create(owner=person, name="P")

    def start(_: int) -> str:
        signed_in = Client()
        signed_in.force_login(person)
        return _start(signed_in, project, "deck.pptx").json()["id"]

    ids = _at_once(5, start)
    assert len(set(ids)) == 1, ids
    assert Run.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_simultaneous_uploads_of_one_file_keep_every_version() -> None:
    person = User.objects.create_user("tester", "correct-horse-battery")
    project = Project.objects.create(owner=person, name="P")

    def upload(index: int) -> object:
        return save_project_file(
            project, "deck.pptx", SimpleUploadedFile("deck.pptx", f"copy {index}".encode())
        )

    results = _at_once(4, upload)
    assert not [result for result in results if isinstance(result, Exception)], results
    stored = ProjectFile.objects.get(project=project, path="deck.pptx")
    versions = FileVersion.objects.filter(project_file=stored)
    numbers = sorted(versions.values_list("number", flat=True))
    assert numbers == [1, 2, 3, 4]
    # The record and the working copy name the same version
    assert stored.sha256 == stored.current_version.sha256


@pytest.mark.django_db
def test_a_new_owner_starts_at_the_front(user: User) -> None:
    assert priority_for(user.id) == 0
    project = Project.objects.create(owner=user, name="P")
    Run.objects.create(project=project, effort="low", model_provider="fake")
    assert priority_for(user.id) == -1
    assert priority_for(None) == 0


@pytest.mark.django_db
def test_a_run_stopped_partway_finishes_with_what_it_has(client: Client, monkeypatch) -> None:
    # A real (fake model) run of a deck, told to stop before its first model call
    from contextlib import contextmanager

    from projects.tests.test_api import _create_project, _deck_bytes, _upload

    @contextmanager
    def stop_at_once(run_id, stop):
        Run.objects.filter(pk=run_id).update(stop_requested=True)
        stop.set()
        yield

    monkeypatch.setattr(tasks, "_watch_for_stop", stop_at_once)
    project = _create_project(client)
    _upload(client, project["id"], {"talk.pptx": _deck_bytes()})
    queued = client.post(
        f"/api/projects/{project['id']}/runs",
        data=json.dumps({"effort": "low", "main_file": "talk.pptx"}),
        content_type="application/json",
    )
    run = Run.objects.get(id=queued.json()["id"])
    assert run.status == Run.Status.SUCCEEDED, run.error_message
    assert run.stop_reason == "stopped"
    assert run.cost_usd == 0
    review = client.get(f"/api/runs/{run.id}/review").json()
    figure = next(e for e in review["elements"] if e["type"] == "figure")
    # Nothing was described, so the picture is left for a person
    assert not figure["alt"]
