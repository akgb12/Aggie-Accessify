import json
from datetime import timedelta

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.utils import timezone

from accounts.models import User
from config.errors import readable_validation
from projects import api as projects_api
from projects.models import Project, Run


def _send(client: Client, method: str, path: str, body: str):
    return getattr(client, method)(path, data=body, content_type="application/json")


@pytest.mark.django_db
def test_broken_json_gets_a_readable_answer(client: Client) -> None:
    response = _send(client, "post", "/api/projects", '{"name": ')
    assert response.status_code == 400
    assert response.json()["detail"].startswith("The request was not valid JSON")


@pytest.mark.django_db
def test_a_field_that_breaks_a_rule_is_named(client: Client) -> None:
    response = _send(client, "patch", "/api/auth/me", json.dumps({"first_name": "x" * 81}))
    assert response.status_code == 422
    body = response.json()
    assert body["field"] == "first_name"
    assert body["detail"].startswith("First name:")
    missing = _send(client, "post", "/api/projects", "{}")
    assert missing.json()["detail"] == "Name: is required."


@pytest.mark.django_db
def test_wrong_types_and_choices_are_refused_in_words(client: Client, user: User) -> None:
    project = Project.objects.create(owner=user, name="P")
    response = _send(client, "post", f"/api/projects/{project.id}/runs", '{"effort": "max"}')
    assert response.status_code == 422
    assert response.json()["field"] == "effort"
    assert client.get("/api/projects/not-a-uuid").json() == {"detail": "Not found."}


@pytest.mark.django_db
def test_a_failure_on_our_side_is_json_with_a_reference(client: Client, monkeypatch) -> None:
    def broken(project):
        raise RuntimeError("storage exploded at /srv/secret/path")

    monkeypatch.setattr(projects_api, "_project_payload", broken)
    response = _send(client, "post", "/api/projects", json.dumps({"name": "P"}))
    assert response.status_code == 500
    detail = response.json()["detail"]
    assert "/srv/secret" not in detail
    assert response["X-Request-ID"] in detail


@pytest.mark.django_db
def test_every_answer_has_a_request_id_and_unknown_paths_are_json(client: Client) -> None:
    response = client.get("/api/no-such-thing")
    assert response.status_code == 404
    assert response.json()["detail"]
    assert len(response["X-Request-ID"]) >= 8
    passed_on = client.get("/api/auth/me", HTTP_X_REQUEST_ID="8f1c2d3e4a5b6c7d-DFW")
    assert passed_on["X-Request-ID"] == "8f1c2d3e4a5b6c7d-DFW"
    forged = client.get("/api/auth/me", HTTP_X_REQUEST_ID="<script>")
    assert forged["X-Request-ID"] != "<script>"


@pytest.mark.django_db
def test_an_upload_carrying_too_many_files_is_refused(client: Client, user: User) -> None:
    project = Project.objects.create(owner=user, name="P")
    files = [SimpleUploadedFile(f"f{number}.txt", b"x") for number in range(25)]
    response = client.post(f"/api/projects/{project.id}/upload", {"files": files})
    assert response.status_code == 400
    assert isinstance(response.json()["detail"], str)
    assert not project.files.exists()


def test_validation_messages_read_as_sentences() -> None:
    detail, field = readable_validation(
        [
            {
                "type": "string_too_long",
                "loc": ["body", "payload", "last_name"],
                "msg": "String should have at most 80 characters",
            }
        ]
    )
    assert (detail, field) == ("Last name: string should have at most 80 characters.", "last_name")
    assert readable_validation([])[1] is None


@pytest.mark.django_db
def test_a_run_cut_off_by_a_stopped_worker_stops_counting_as_running(
    client: Client, user: User
) -> None:
    project = Project.objects.create(owner=user, name="P")
    hours_ago = timezone.now() - timedelta(hours=3)
    stuck = Run.objects.create(
        project=project, effort="low", model_provider="fake", status="running"
    )
    Run.objects.filter(pk=stuck.pk).update(started_at=hours_ago)
    busy = Run.objects.create(
        project=project,
        effort="low",
        model_provider="fake",
        status="running",
        started_at=timezone.now(),
    )
    assert client.get(f"/api/runs/{stuck.id}").json()["status"] == "failed"
    assert client.get(f"/api/runs/{busy.id}").json()["status"] == "running"
