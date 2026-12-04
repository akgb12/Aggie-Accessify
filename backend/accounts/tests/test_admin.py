import json
from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.cache import cache
from django.core.management import call_command
from django.test import Client
from django.utils import timezone

from accounts.codes import email_problem, normalize_code
from accounts.models import AccessCode, AccountRequest, KeyBudget, PasswordResetCode, User
from accounts.usage import charge_run
from projects.models import Project, Run

GOOD_PASSWORD = "maroon-and-white-2026"


@pytest.fixture(autouse=True)
def clear_throttle():
    cache.clear()


@pytest.fixture
def admin(db) -> User:
    return User.objects.create_user(
        "boss", GOOD_PASSWORD, first_name="Yi", last_name="Zhou", role=User.Role.ADMIN
    )


@pytest.fixture
def admin_client(admin: User) -> Client:
    signed_in = Client()
    signed_in.force_login(admin)
    return signed_in


def _post(client: Client, path: str, body: dict[str, object] | None = None):
    return client.post(path, data=json.dumps(body or {}), content_type="application/json")


def _details(**overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "username": "jdoe",
        "email": "jdoe@tamu.edu",
        "first_name": "Jane",
        "last_name": "Doe",
        "password": GOOD_PASSWORD,
        "confirm_password": GOOD_PASSWORD,
    }
    body.update(overrides)
    return body


@pytest.mark.parametrize(
    ("email", "allowed"),
    [
        ("netid@tamu.edu", True),
        ("netid@email.tamu.edu", True),
        ("netid@cse.tamu.edu", True),
        ("netid@gmail.com", False),
        ("netid@tamu.edu.evil.com", False),
        ("netid@nottamu.edu", False),
        ("not an email", False),
    ],
)
def test_only_texas_am_addresses_are_allowed(email: str, allowed: bool) -> None:
    assert (email_problem(email) is None) is allowed


def test_a_code_is_read_however_it_was_typed() -> None:
    assert normalize_code(" k7qm x2rd-9tpa ") == "K7QM-X2RD-9TPA"


@pytest.mark.django_db
def test_the_first_step_names_the_field_that_is_wrong() -> None:
    assert _post(Client(), "/api/auth/register/check", _details()).status_code == 200
    gmail = _post(Client(), "/api/auth/register/check", _details(email="jane@gmail.com"))
    assert gmail.status_code == 400
    assert gmail.json()["field"] == "email"
    assert "tamu.edu" in gmail.json()["detail"]
    mismatch = _post(Client(), "/api/auth/register/check", _details(confirm_password="different!!"))
    assert mismatch.json()["field"] == "confirm_password"
    User.objects.create_user("taken", GOOD_PASSWORD, email="jdoe@tamu.edu")
    taken = _post(Client(), "/api/auth/register/check", _details())
    assert taken.status_code == 409
    assert taken.json()["field"] == "email"
    assert User.objects.count() == 1


@pytest.mark.django_db
def test_an_access_code_makes_one_account_and_is_then_gone(admin_client: Client) -> None:
    code = _post(admin_client, "/api/admin/access-codes").json()["code"]
    typed = code.lower().replace("-", " ")
    created = _post(Client(), "/api/auth/register", {**_details(), "access_code": typed})
    assert created.status_code == 201
    assert created.json()["role"] == "user"
    assert created.json()["email"] == "jdoe@tamu.edu"
    assert User.objects.get(username="jdoe").usage_limit_usd == Decimal("15.00")
    assert not AccessCode.objects.filter(code=code).exists()
    again = _post(
        Client(),
        "/api/auth/register",
        {**_details(username="jroe", email="jroe@tamu.edu"), "access_code": code},
    )
    assert again.status_code == 400
    assert again.json()["field"] == "access_code"


@pytest.mark.django_db
def test_sign_up_without_a_good_code_makes_nothing() -> None:
    response = _post(
        Client(), "/api/auth/register", {**_details(), "access_code": "AAAA-BBBB-CCCC"}
    )
    assert response.status_code == 400
    assert response.json()["field"] == "access_code"
    assert User.objects.count() == 0


@pytest.mark.django_db
def test_an_unused_code_stops_working_after_fourteen_days(
    admin_client: Client, admin: User
) -> None:
    old = AccessCode.objects.create(code="OLDD-CODE-0001", created_by=admin)
    AccessCode.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=15))
    fresh = AccessCode.objects.create(code="NEWW-CODE-0002", created_by=admin)
    listed = admin_client.get("/api/admin/access-codes").json()
    assert [item["code"] for item in listed] == [fresh.code]
    assert listed[0]["created_by"] == "Yi Zhou"
    response = _post(Client(), "/api/auth/register", {**_details(), "access_code": old.code})
    assert response.status_code == 400


@pytest.mark.django_db
def test_sign_in_with_the_email_address_too() -> None:
    User.objects.create_user("jdoe", GOOD_PASSWORD, email="jdoe@tamu.edu")
    client = Client()
    signed_in = _post(
        client, "/api/auth/login", {"username": "JDoe@TAMU.edu", "password": GOOD_PASSWORD}
    )
    assert signed_in.status_code == 200
    assert signed_in.json()["username"] == "jdoe"


@pytest.mark.django_db
def test_admin_pages_are_only_for_admins(client: Client) -> None:
    anonymous = Client()
    for method, path in [
        ("get", "/api/admin/overview"),
        ("get", "/api/admin/users"),
        ("get", "/api/admin/access-codes"),
        ("post", "/api/admin/access-codes"),
        ("get", "/api/admin/requests"),
    ]:
        assert getattr(anonymous, method)(path).status_code == 401, path
        assert getattr(client, method)(path).status_code == 403, path
    assert AccessCode.objects.count() == 0


@pytest.mark.django_db
def test_the_overview_follows_the_key(admin_client: Client, user: User) -> None:
    response = admin_client.put(
        "/api/admin/budget", data=json.dumps({"budget_usd": "25"}), content_type="application/json"
    )
    assert response.status_code == 200
    run = Run.objects.create(
        project=Project.objects.create(owner=user, name="P"),
        effort="low",
        model_provider="fake",
        cost_usd=Decimal("2.50"),
    )
    charge_run(run)
    run.project.delete()
    overview = admin_client.get("/api/admin/overview").json()
    assert overview["budget_usd"] == 25.0
    assert overview["spent_usd"] == 2.5
    assert overview["left_usd"] == 22.5
    # Two accounts at $15 each, one of them $2.50 in
    assert overview["allowances_left_usd"] == 27.5
    assert overview["accounts"] == 2
    assert overview["admins"] == 1
    assert KeyBudget.load().spent_usd == Decimal("2.50")


@pytest.mark.django_db
def test_roles_change_but_one_admin_always_stays(
    admin_client: Client, admin: User, user: User
) -> None:
    def set_role(target: User, role: str):
        return admin_client.patch(
            f"/api/admin/users/{target.id}",
            data=json.dumps({"role": role}),
            content_type="application/json",
        )

    assert set_role(admin, "user").status_code == 400
    assert set_role(user, "admin").json()["role"] == "admin"
    assert set_role(admin, "user").status_code == 200
    admin.refresh_from_db()
    assert admin.role == "user"


@pytest.mark.django_db
def test_a_usage_request_is_approved_with_the_amount_the_admin_chooses(
    admin_client: Client, client: Client, user: User
) -> None:
    assert _post(client, "/api/auth/usage-request", {"amount_usd": "10"}).status_code == 200
    assert _post(client, "/api/auth/usage-request", {"amount_usd": "12.50"}).status_code == 200
    assert client.get("/api/auth/usage").json()["requested_usd"] == 12.5
    listed = admin_client.get("/api/admin/requests").json()
    assert len(listed) == 1
    assert listed[0]["kind"] == "usage"
    assert listed[0]["amount_usd"] == 12.5
    assert listed[0]["user"]["remaining_usd"] == 15.0
    approved = _post(
        admin_client, f"/api/admin/requests/{listed[0]['id']}/approve", {"add_usd": "8"}
    )
    assert approved.json()["detail"] == "Added $8.00. Test User now has $23.00 left of $23.00."
    user.refresh_from_db()
    assert user.usage_limit_usd == Decimal("23.00")
    assert AccountRequest.objects.count() == 0
    assert client.get("/api/auth/usage").json()["requested_usd"] is None


@pytest.mark.django_db
def test_a_request_can_be_withdrawn_or_dismissed(
    admin_client: Client, client: Client, user: User
) -> None:
    _post(client, "/api/auth/usage-request", {"amount_usd": "5"})
    assert client.delete("/api/auth/usage-request").status_code == 200
    assert AccountRequest.objects.count() == 0
    _post(client, "/api/auth/usage-request", {"amount_usd": "5"})
    item = AccountRequest.objects.get()
    assert admin_client.delete(f"/api/admin/requests/{item.id}").status_code == 200
    user.refresh_from_db()
    assert user.usage_limit_usd == Decimal("15.00")


@pytest.mark.django_db
def test_a_forgotten_password_is_reset_with_an_admins_code(admin_client: Client) -> None:
    user = User.objects.create_user("jdoe", GOOD_PASSWORD, email="jdoe@tamu.edu")
    known = _post(Client(), "/api/auth/password-reset/request", {"username": "jdoe"})
    unknown = _post(Client(), "/api/auth/password-reset/request", {"username": "nobody"})
    assert known.json() == unknown.json()
    request = AccountRequest.objects.get()
    assert request.kind == "password_reset"
    made = _post(admin_client, f"/api/admin/users/{user.id}/reset-code").json()
    assert AccountRequest.objects.count() == 0
    assert "Jane" not in made["detail"]
    reset = {
        "username": "jdoe@tamu.edu",
        "code": made["code"],
        "new_password": "a-fresh-passphrase-here",
        "confirm_password": "a-fresh-passphrase-here",
    }
    wrong = _post(Client(), "/api/auth/password-reset", {**reset, "code": "AAAA-BBBB-CCCC"})
    assert wrong.status_code == 400
    assert wrong.json()["field"] == "code"
    browser = Client()
    assert _post(browser, "/api/auth/password-reset", reset).status_code == 200
    assert browser.get("/api/auth/me").status_code == 200
    user.refresh_from_db()
    assert user.check_password("a-fresh-passphrase-here")
    assert not PasswordResetCode.objects.exists()
    assert _post(Client(), "/api/auth/password-reset", reset).status_code == 400


@pytest.mark.django_db
def test_a_reset_code_expires(admin_client: Client) -> None:
    user = User.objects.create_user("jdoe", GOOD_PASSWORD)
    code = _post(admin_client, f"/api/admin/users/{user.id}/reset-code").json()["code"]
    PasswordResetCode.objects.update(created_at=timezone.now() - timedelta(hours=73))
    response = _post(
        Client(),
        "/api/auth/password-reset",
        {
            "username": "jdoe",
            "code": code,
            "new_password": "a-fresh-passphrase-here",
            "confirm_password": "a-fresh-passphrase-here",
        },
    )
    assert response.status_code == 400


@pytest.mark.django_db
def test_the_first_admin_is_made_from_the_command_line(user: User) -> None:
    call_command("set_role", "Tester", "admin")
    user.refresh_from_db()
    assert user.is_admin
