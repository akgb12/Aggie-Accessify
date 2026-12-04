import logging
import re
from typing import Any

from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.middleware.csrf import get_token
from django.utils import timezone
from ninja import Router, Status
from ninja.errors import HttpError
from ninja.security import SessionAuth
from ninja.utils import check_csrf

from accounts.codes import (
    drop_expired_access_codes,
    email_problem,
    normalize_code,
    reset_code_matches,
)
from accounts.models import (
    DEFAULT_PREFERENCES,
    AccessCode,
    AccountRequest,
    PasswordResetCode,
    User,
)
from accounts.schemas import (
    FieldErrorSchema,
    LoginSchema,
    MessageSchema,
    PasswordChangeSchema,
    PasswordConfirmSchema,
    PasswordResetSchema,
    ProfileUpdateSchema,
    RegisterDetailsSchema,
    RegisterSchema,
    ResetRequestSchema,
    UsageRequestSchema,
    UsageSchema,
    UserSchema,
)
from accounts.throttle import client_ip, count, forget, over_limit
from accounts.usage import remaining_usd
from projects.models import Project, Run
from projects.services import delete_project_completely

logger = logging.getLogger(__name__)
router = Router(tags=["accounts"])
session_auth = SessionAuth()


class FromTheApp:
    # For what anyone may do signed out (sign in, sign up, reset a password): the request must
    # still come from the app's own pages, with the CSRF token it was given, so another site
    # cannot sign a visitor in or out behind their back
    def __call__(self, request):
        if check_csrf(request) is not None:
            raise HttpError(403, "This page is out of date. Reload it and try again.")
        return True


from_the_app = FromTheApp()

USERNAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{2,31}$")
LOCKOUT_SECONDS = 15 * 60
# Failed tries one account may take before it is locked for a while
MAX_FAILED_LOGINS = 5
# What one address may try, across all accounts, before it waits: wrong passwords and reset
# codes, sign-up attempts (which also say whether a username is taken), and reset requests
MAX_FAILED_LOGINS_PER_ADDRESS = 30
MAX_SIGN_UPS_PER_ADDRESS = 30
SIGN_UP_SECONDS = 60 * 60
MAX_RESET_REQUESTS_PER_ADDRESS = 5
TOO_MANY = "Too many attempts. Try again in a few minutes."


def _user_payload(user: User) -> dict[str, Any]:
    # Merge stored preferences over the defaults so new options appear for old accounts
    return {
        "id": user.id,
        "username": user.username,
        "email": user.email,
        "first_name": user.first_name,
        "last_name": user.last_name,
        "role": user.role,
        "preferences": {**DEFAULT_PREFERENCES, **user.preferences},
        "created_at": user.created_at,
    }


def _password_problem(password: str, confirm: str, user: User | None = None) -> str | None:
    # Check the confirmation and Django's password rules; return a readable problem or None
    if password != confirm:
        return "The two passwords do not match."
    try:
        validate_password(password, user)
    except ValidationError as error:
        return " ".join(error.messages)
    return None


def _check_attempts(request, username: str) -> None:
    # Refuse a sign-in or reset once the account or the address has failed too often
    if over_limit("sign-in", username, MAX_FAILED_LOGINS):
        raise HttpError(429, "Too many failed attempts. Try again in a few minutes.")
    if over_limit("sign-in-address", client_ip(request), MAX_FAILED_LOGINS_PER_ADDRESS):
        raise HttpError(429, TOO_MANY)


def _count_failure(request, username: str) -> None:
    address = client_ip(request)
    failures = count("sign-in", username, LOCKOUT_SECONDS)
    count("sign-in-address", address, LOCKOUT_SECONDS)
    if failures == MAX_FAILED_LOGINS:
        logger.warning("Locked %s for a while after %d failed tries", username, failures)


def _count_sign_up(request) -> None:
    # Each sign-up step counts, so usernames cannot be checked one after another
    address = client_ip(request)
    if over_limit("sign-up-address", address, MAX_SIGN_UPS_PER_ADDRESS):
        raise HttpError(429, TOO_MANY)
    count("sign-up-address", address, SIGN_UP_SECONDS)


@router.get("/csrf", auth=None, response=MessageSchema)
def csrf(request):
    # Hand the browser a CSRF cookie before it signs in or registers
    get_token(request)
    return {"detail": "ok"}


class FieldProblem(Exception):
    # Something typed is not right; status, the field it is about, and what to tell the person
    def __init__(self, status: int, field: str | None, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.field = field
        self.detail = detail


def _check_details(payload: RegisterDetailsSchema) -> tuple[str, str, str, str]:
    # Check everything but the access code; return the cleaned username, email and names
    username = payload.username.strip().lower()
    email = payload.email.strip().lower()
    first_name = payload.first_name.strip()
    last_name = payload.last_name.strip()
    if not first_name:
        raise FieldProblem(400, "first_name", "Enter your first name.")
    if not last_name:
        raise FieldProblem(400, "last_name", "Enter your last name.")
    problem = email_problem(email)
    if problem:
        raise FieldProblem(400, "email", problem)
    if not USERNAME_PATTERN.match(username):
        raise FieldProblem(
            400,
            "username",
            "Use your TAMU username: 3 to 32 letters or numbers "
            "(dots, dashes and underscores allowed).",
        )
    candidate = User(username=username, email=email, first_name=first_name, last_name=last_name)
    problem = _password_problem(payload.password, payload.confirm_password, candidate)
    if problem:
        field = "confirm_password" if "do not match" in problem else "password"
        raise FieldProblem(400, field, problem)
    if User.objects.filter(username=username).exists():
        raise FieldProblem(
            409, "username", "That username already has an account. Sign in instead."
        )
    if User.objects.filter(email=email).exists():
        raise FieldProblem(
            409, "email", "That email address already has an account. Sign in instead."
        )
    return username, email, first_name, last_name


def _field_error(problem: FieldProblem) -> Status:
    return Status(problem.status, {"detail": problem.detail, "field": problem.field})


@router.post(
    "/register/check",
    auth=from_the_app,
    response={200: MessageSchema, 400: FieldErrorSchema, 409: FieldErrorSchema, 429: MessageSchema},
)
def check_registration(request, payload: RegisterDetailsSchema):
    # The first step of sign-up: are the details good enough to ask for an access code?
    _count_sign_up(request)
    try:
        _check_details(payload)
    except FieldProblem as problem:
        return _field_error(problem)
    return {"detail": "ok"}


@router.post(
    "/register",
    auth=from_the_app,
    response={201: UserSchema, 400: FieldErrorSchema, 409: FieldErrorSchema, 429: MessageSchema},
)
def register(request, payload: RegisterSchema):
    # Create an account with an access code an admin gave out, which is then used up, and sign
    # it in
    _count_sign_up(request)
    try:
        username, email, first_name, last_name = _check_details(payload)
    except FieldProblem as problem:
        return _field_error(problem)
    drop_expired_access_codes()
    wrong_code = {
        "detail": "That access code is not valid. Check it, or ask an admin for a new one.",
        "field": "access_code",
    }
    try:
        with transaction.atomic():
            # Locking the code means two people cannot both use it
            code = (
                AccessCode.objects.select_for_update()
                .filter(code=normalize_code(payload.access_code))
                .first()
            )
            if code is None:
                return Status(400, wrong_code)
            code.delete()
            user = User.objects.create_user(
                username,
                payload.password,
                email=email,
                first_name=first_name,
                last_name=last_name,
            )
    except IntegrityError:
        # Someone else took the username or email at the same moment
        taken = {"detail": "That account was just created. Sign in instead.", "field": None}
        return Status(409, taken)
    login(request, user)
    return Status(201, _user_payload(user))


def _find_account(identifier: str) -> User | None:
    # An account by its TAMU username or its email address
    typed = identifier.strip().lower()
    if "@" in typed:
        return User.objects.filter(email=typed).first()
    return User.objects.filter(username=typed).first()


@router.post(
    "/login",
    auth=from_the_app,
    response={200: UserSchema, 400: MessageSchema, 429: MessageSchema},
)
def sign_in(request, payload: LoginSchema):
    # Sign in with a username and password; repeated failures lock the username briefly
    account = _find_account(payload.username)
    username = account.username if account else payload.username.strip().lower()
    _check_attempts(request, username)
    user = authenticate(request, username=username, password=payload.password)
    if user is None:
        _count_failure(request, username)
        raise HttpError(400, "Incorrect username or password.")
    forget("sign-in", username)
    login(request, user)
    return _user_payload(user)


@router.post(
    "/password-reset/request", auth=from_the_app, response={200: MessageSchema, 429: MessageSchema}
)
def request_password_reset(request, payload: ResetRequestSchema):
    # Ask an admin for a reset code. The answer is the same whether or not the account exists,
    # so it cannot be used to find out who has one.
    address = client_ip(request)
    if over_limit("reset-request-address", address, MAX_RESET_REQUESTS_PER_ADDRESS):
        raise HttpError(429, TOO_MANY)
    count("reset-request-address", address, SIGN_UP_SECONDS)
    user = _find_account(payload.username)
    if user is not None:
        AccountRequest.objects.update_or_create(user=user, kind=AccountRequest.Kind.PASSWORD_RESET)
    return {
        "detail": "Your request was sent. An admin will give you a reset code, by email or in "
        "person, if an account has that username."
    }


@router.post(
    "/password-reset",
    auth=from_the_app,
    response={200: UserSchema, 400: FieldErrorSchema, 429: MessageSchema},
)
def reset_password(request, payload: PasswordResetSchema):
    # Set a new password with the one-time code an admin gave out, and sign in
    user = _find_account(payload.username)
    username = user.username if user else payload.username.strip().lower()
    _check_attempts(request, username)
    if user is None or not reset_code_matches(user, payload.code):
        _count_failure(request, username)
        return Status(
            400,
            {
                "detail": "That username and reset code do not match, or the code has expired. "
                "Ask an admin for a new one.",
                "field": "code",
            },
        )
    problem = _password_problem(payload.new_password, payload.confirm_password, user)
    if problem:
        field = "confirm_password" if "do not match" in problem else "new_password"
        return Status(400, {"detail": problem, "field": field})
    user.set_password(payload.new_password)
    user.save(update_fields=["password"])
    PasswordResetCode.objects.filter(user=user).delete()
    AccountRequest.objects.filter(user=user, kind=AccountRequest.Kind.PASSWORD_RESET).delete()
    forget("sign-in", username)
    login(request, user)
    return _user_payload(user)


@router.post("/logout", auth=from_the_app, response=MessageSchema)
def sign_out(request):
    # End the session; fine to call when already signed out
    logout(request)
    return {"detail": "Signed out."}


@router.get("/me", auth=session_auth, response=UserSchema)
def me(request):
    # Return the signed-in user
    return _user_payload(request.user)


@router.patch("/me", auth=session_auth, response=UserSchema)
def update_me(request, payload: ProfileUpdateSchema):
    # Update name and preferences
    user: User = request.user
    if payload.first_name is not None:
        user.first_name = payload.first_name.strip()
    if payload.last_name is not None:
        user.last_name = payload.last_name.strip()
    if not user.first_name or not user.last_name:
        raise HttpError(400, "Name cannot be blank.")
    if payload.preferences is not None:
        user.preferences = {**DEFAULT_PREFERENCES, **payload.preferences.model_dump()}
    user.save(update_fields=["first_name", "last_name", "preferences"])
    return _user_payload(user)


@router.post("/password", auth=session_auth, response={200: MessageSchema, 400: MessageSchema})
def change_password(request, payload: PasswordChangeSchema):
    # Change the password and keep this browser signed in
    user: User = request.user
    if not user.check_password(payload.current_password):
        raise HttpError(400, "Current password is incorrect.")
    problem = _password_problem(payload.new_password, payload.confirm_password, user)
    if problem:
        raise HttpError(400, problem)
    user.set_password(payload.new_password)
    user.save(update_fields=["password"])
    update_session_auth_hash(request, user)
    return {"detail": "Password updated."}


@router.get("/usage", auth=session_auth, response=UsageSchema)
def usage(request):
    # Summarize this account's runs and model spend
    runs = Run.objects.filter(project__owner=request.user)
    month_start = timezone.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    totals = runs.aggregate(
        input=Sum("input_tokens"), output=Sum("output_tokens"), cost=Sum("cost_usd")
    )
    month = runs.filter(created_at__gte=month_start).aggregate(cost=Sum("cost_usd"))
    asked = AccountRequest.objects.filter(user=request.user, kind=AccountRequest.Kind.USAGE).first()
    return {
        "projects": Project.objects.filter(owner=request.user).count(),
        "runs": runs.count(),
        "succeeded_runs": runs.filter(status=Run.Status.SUCCEEDED).count(),
        "input_tokens": totals["input"] or 0,
        "output_tokens": totals["output"] or 0,
        "cost_usd": float(totals["cost"] or 0),
        "cost_usd_this_month": float(month["cost"] or 0),
        "limit_usd": float(request.user.usage_limit_usd),
        "spent_usd": float(request.user.spent_usd),
        "remaining_usd": float(remaining_usd(request.user)),
        "requested_usd": float(asked.amount_usd) if asked and asked.amount_usd else None,
        "requested_at": asked.created_at if asked else None,
    }


@router.post("/usage-request", auth=session_auth, response=MessageSchema)
def request_more_usage(request, payload: UsageRequestSchema):
    # Ask an admin for more usage; asking again replaces the amount
    AccountRequest.objects.update_or_create(
        user=request.user,
        kind=AccountRequest.Kind.USAGE,
        defaults={"amount_usd": payload.amount_usd},
    )
    return {"detail": f"Asked for ${payload.amount_usd:.2f} more. An admin will look at it."}


@router.delete("/usage-request", auth=session_auth, response=MessageSchema)
def withdraw_usage_request(request):
    AccountRequest.objects.filter(user=request.user, kind=AccountRequest.Kind.USAGE).delete()
    return {"detail": "Request withdrawn."}


def _delete_projects(user: User) -> int:
    # Delete every project this user owns along with its stored files
    count = 0
    for project in Project.objects.filter(owner=user).prefetch_related("files", "runs"):
        delete_project_completely(project)
        count += 1
    return count


@router.delete("/projects", auth=session_auth, response={200: MessageSchema})
def delete_all_projects(request):
    # Data controls: remove all of this account's projects
    count = _delete_projects(request.user)
    return {"detail": f"Deleted {count} {'project' if count == 1 else 'projects'}."}


@router.post("/delete", auth=session_auth, response={200: MessageSchema, 400: MessageSchema})
def delete_account(request, payload: PasswordConfirmSchema):
    # Permanently delete the account, its projects and its stored files
    user: User = request.user
    if not user.check_password(payload.password):
        raise HttpError(400, "Password is incorrect.")
    if user.is_admin and not User.objects.filter(role=User.Role.ADMIN).exclude(pk=user.pk).exists():
        raise HttpError(400, "Make someone else an admin before deleting the last admin account.")
    _delete_projects(user)
    logout(request)
    user.delete()
    return {"detail": "Account deleted."}
