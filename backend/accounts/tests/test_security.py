import json

import pytest
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client

from accounts import api as accounts_api
from accounts.models import User
from projects import api as projects_api
from projects import storage
from projects.models import Project, Run

GOOD_PASSWORD = "maroon-and-white-2026"


@pytest.fixture(autouse=True)
def clear_throttle():
    cache.clear()


def _post(client: Client, path: str, body: dict[str, object], **extra: object):
    return client.post(path, data=json.dumps(body), content_type="application/json", **extra)


@pytest.mark.django_db
def test_signing_in_needs_the_apps_csrf_token(user: User) -> None:
    strict = Client(enforce_csrf_checks=True)
    body = {"username": "tester", "password": "correct-horse-battery"}
    assert _post(strict, "/api/auth/login", body).status_code == 403
    strict.get("/api/auth/csrf")
    token = strict.cookies["csrftoken"].value
    assert _post(strict, "/api/auth/login", body, headers={"X-CSRFToken": token}).status_code == 200


@pytest.mark.django_db
def test_one_address_cannot_guess_passwords_across_many_accounts(settings) -> None:
    for number in range(accounts_api.MAX_FAILED_LOGINS_PER_ADDRESS):
        wrong = {"username": f"someone{number}", "password": "not-the-password"}
        assert _post(Client(), "/api/auth/login", wrong).status_code == 400
    User.objects.create_user("jdoe", GOOD_PASSWORD)
    right = {"username": "jdoe", "password": GOOD_PASSWORD}
    assert _post(Client(), "/api/auth/login", right).status_code == 429
    # Somewhere else is not held up
    elsewhere = _post(Client(REMOTE_ADDR="10.0.0.9"), "/api/auth/login", right)
    assert elsewhere.status_code == 200


@pytest.mark.django_db
def test_sign_up_checks_from_one_address_are_limited() -> None:
    details = {
        "username": "jdoe",
        "email": "jdoe@tamu.edu",
        "first_name": "Jane",
        "last_name": "Doe",
        "password": GOOD_PASSWORD,
        "confirm_password": GOOD_PASSWORD,
    }
    for _ in range(accounts_api.MAX_SIGN_UPS_PER_ADDRESS):
        assert _post(Client(), "/api/auth/register/check", details).status_code == 200
    assert _post(Client(), "/api/auth/register/check", details).status_code == 429


@pytest.mark.django_db
def test_the_worker_names_the_address_only_with_its_key(settings) -> None:
    settings.ORIGIN_KEY = "worker-secret"
    wrong = {"username": "nobody", "password": "not-the-password"}
    assert _post(Client(), "/api/auth/login", wrong).status_code == 403
    assert Client().get("/api/health").status_code == 200
    worker = {"HTTP_X_ORIGIN_KEY": "worker-secret"}
    for number in range(accounts_api.MAX_FAILED_LOGINS_PER_ADDRESS):
        guess = {**wrong, "username": f"someone{number}"}
        _post(Client(**worker, HTTP_X_CLIENT_IP="203.0.113.5"), "/api/auth/login", guess)
    blocked = _post(Client(**worker, HTTP_X_CLIENT_IP="203.0.113.5"), "/api/auth/login", wrong)
    assert blocked.status_code == 429
    other = _post(Client(**worker, HTTP_X_CLIENT_IP="203.0.113.6"), "/api/auth/login", wrong)
    assert other.status_code == 400


@pytest.mark.django_db
def test_api_answers_carry_protective_headers(client: Client) -> None:
    response = client.get("/api/auth/me")
    assert response["X-Content-Type-Options"] == "nosniff"
    assert response["X-Frame-Options"] == "DENY"
    assert "sandbox" in response["Content-Security-Policy"]


def test_the_api_map_is_published_only_in_development(settings) -> None:
    # The live site runs without DEBUG, so the docs are left out when the URLs are built
    from config.urls import api

    assert api.docs_url is None
    assert (api.openapi_url is None) is not settings.DEBUG


@pytest.mark.django_db
def test_the_last_admin_cannot_delete_their_account() -> None:
    admin = User.objects.create_user("boss", GOOD_PASSWORD, role=User.Role.ADMIN)
    signed_in = Client()
    signed_in.force_login(admin)
    response = _post(signed_in, "/api/auth/delete", {"password": GOOD_PASSWORD})
    assert response.status_code == 400
    assert User.objects.filter(pk=admin.pk).exists()


@pytest.mark.django_db
def test_uploads_are_held_to_the_size_limits(client: Client, user: User, monkeypatch) -> None:
    project = Project.objects.create(owner=user, name="P")
    monkeypatch.setattr(storage, "MAX_FILE_BYTES", 10)
    too_big = client.post(
        f"/api/projects/{project.id}/upload",
        {"files": [SimpleUploadedFile("deck.pptx", b"x" * 11)]},
    )
    assert too_big.status_code == 400
    assert "deck.pptx" in too_big.json()["detail"]
    monkeypatch.setattr(storage, "MAX_FILE_BYTES", 100)
    monkeypatch.setattr(storage, "MAX_ACCOUNT_BYTES", 15)
    first = client.post(
        f"/api/projects/{project.id}/upload",
        {"files": [SimpleUploadedFile("a.txt", b"x" * 10)]},
    )
    assert first.status_code == 200
    second = client.post(
        f"/api/projects/{project.id}/upload",
        {"files": [SimpleUploadedFile("b.txt", b"x" * 10)]},
    )
    assert second.status_code == 400
    assert "storage" in second.json()["detail"]


@pytest.mark.django_db
def test_one_account_cannot_fill_the_queue(client: Client, user: User, monkeypatch) -> None:
    monkeypatch.setattr(projects_api, "MAX_ACTIVE_RUNS", 2)
    project = Project.objects.create(owner=user, name="P")
    for _ in range(2):
        Run.objects.create(project=project, effort="low", model_provider="fake")
    response = _post(client, f"/api/projects/{project.id}/runs", {"effort": "low"})
    assert response.status_code == 429
