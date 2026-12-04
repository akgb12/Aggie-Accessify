from decimal import Decimal
from typing import Any

from django.db import transaction
from django.db.models import F
from django.shortcuts import get_object_or_404
from ninja import Router, Status
from ninja.errors import HttpError
from ninja.security import SessionAuth

from accounts.codes import access_code_expiry, drop_expired_access_codes, make_reset_code, new_code
from accounts.models import AccessCode, AccountRequest, KeyBudget, User
from accounts.schemas import (
    AccessCodeSchema,
    AccountRequestSchema,
    AddUsageSchema,
    AdminOverviewSchema,
    AdminUserSchema,
    BudgetSchema,
    MessageSchema,
    ResetCodeSchema,
    RoleSchema,
)
from accounts.usage import remaining_usd


class AdminAuth(SessionAuth):
    # Signed in and an admin; anyone else gets 401 or 403 before an admin endpoint runs
    def authenticate(self, request, key):
        user = super().authenticate(request, key)
        if user is not None and not user.is_admin:
            raise HttpError(403, "Only admins can do that.")
        return user


router = Router(tags=["admin"], auth=AdminAuth())


def _admin_user(user: User) -> dict[str, Any]:
    return {
        "id": user.id,
        "username": user.username,
        "email": user.email,
        "first_name": user.first_name,
        "last_name": user.last_name,
        "role": user.role,
        "limit_usd": float(user.usage_limit_usd),
        "spent_usd": float(user.spent_usd),
        "remaining_usd": float(remaining_usd(user)),
        "created_at": user.created_at,
        "last_login": user.last_login,
    }


def _name(user: User) -> str:
    return user.get_full_name() or user.username


@router.get("/overview", response=AdminOverviewSchema)
def overview(request):
    drop_expired_access_codes()
    key = KeyBudget.load()
    users = User.objects.all()
    left_per_account = sum(
        (max(Decimal(0), u.usage_limit_usd - u.spent_usd) for u in users), Decimal(0)
    )
    return {
        "budget_usd": float(key.budget_usd),
        "spent_usd": float(key.spent_usd),
        "left_usd": float(key.budget_usd - key.spent_usd),
        "allowances_left_usd": float(left_per_account),
        "accounts": users.count(),
        "admins": users.filter(role=User.Role.ADMIN).count(),
        "open_requests": AccountRequest.objects.count(),
        "active_codes": AccessCode.objects.count(),
    }


@router.put("/budget", response=AdminOverviewSchema)
def set_budget(request, payload: BudgetSchema):
    # What the model key holds, as an admin reads it from the provider's billing page
    KeyBudget.load()
    KeyBudget.objects.filter(pk=1).update(budget_usd=payload.budget_usd)
    return overview(request)


@router.get("/users", response=list[AdminUserSchema])
def list_users(request):
    return [_admin_user(user) for user in User.objects.order_by("-created_at")]


@router.patch("/users/{user_id}", response={200: AdminUserSchema, 400: MessageSchema})
def set_role(request, user_id: int, payload: RoleSchema):
    with transaction.atomic():
        user = get_object_or_404(User.objects.select_for_update(), pk=user_id)
        admins = User.objects.select_for_update().filter(role=User.Role.ADMIN)
        if user.is_admin and payload.role != User.Role.ADMIN and admins.count() <= 1:
            raise HttpError(400, "There must always be at least one admin.")
        user.role = payload.role
        user.save(update_fields=["role"])
    return _admin_user(user)


def _add_usage(user_id: int, amount: Decimal) -> tuple[User, str]:
    User.objects.filter(pk=user_id).update(usage_limit_usd=F("usage_limit_usd") + amount)
    user = User.objects.get(pk=user_id)
    message = (
        f"Added ${amount:.2f}. {_name(user)} now has ${remaining_usd(user):.2f} left "
        f"of ${user.usage_limit_usd:.2f}."
    )
    return user, message


@router.post("/users/{user_id}/usage", response=MessageSchema)
def add_usage(request, user_id: int, payload: AddUsageSchema):
    get_object_or_404(User, pk=user_id)
    _, message = _add_usage(user_id, payload.add_usd)
    return {"detail": message}


@router.post("/users/{user_id}/reset-code", response=ResetCodeSchema)
def create_reset_code(request, user_id: int):
    # A one-time code to hand to the person; it is shown only now. It also closes their
    # password reset request, if they made one.
    user = get_object_or_404(User, pk=user_id)
    code, expires_at = make_reset_code(user)
    AccountRequest.objects.filter(user=user, kind=AccountRequest.Kind.PASSWORD_RESET).delete()
    return {
        "code": code,
        "expires_at": expires_at,
        "detail": f"Reset code made for {_name(user)}.",
    }


def _access_code(code: AccessCode) -> dict[str, Any]:
    return {
        "id": code.id,
        "code": code.code,
        "created_at": code.created_at,
        "expires_at": access_code_expiry(code),
        "created_by": _name(code.created_by) if code.created_by else None,
    }


@router.get("/access-codes", response=list[AccessCodeSchema])
def list_access_codes(request):
    drop_expired_access_codes()
    codes = AccessCode.objects.select_related("created_by")
    return [_access_code(code) for code in codes]


@router.post("/access-codes", response={201: AccessCodeSchema})
def create_access_code(request):
    code = AccessCode.objects.create(code=new_code(), created_by=request.user)
    return Status(201, _access_code(code))


@router.get("/requests", response=list[AccountRequestSchema])
def list_requests(request):
    requests = AccountRequest.objects.select_related("user")
    return [
        {
            "id": item.id,
            "kind": item.kind,
            "amount_usd": float(item.amount_usd) if item.amount_usd is not None else None,
            "created_at": item.created_at,
            "user": _admin_user(item.user),
        }
        for item in requests
    ]


@router.post("/requests/{request_id}/approve", response={200: MessageSchema, 400: MessageSchema})
def approve_usage_request(request, request_id: int, payload: AddUsageSchema):
    # Add the amount the admin chose to the person's limit, and close the request
    with transaction.atomic():
        item = get_object_or_404(AccountRequest.objects.select_for_update(), pk=request_id)
        if item.kind != AccountRequest.Kind.USAGE:
            raise HttpError(400, "Only a request for more usage can be approved this way.")
        _, message = _add_usage(item.user_id, payload.add_usd)
        item.delete()
    return {"detail": message}


@router.delete("/requests/{request_id}", response=MessageSchema)
def dismiss_request(request, request_id: int):
    # Close a request without doing anything for it
    item = get_object_or_404(AccountRequest.objects.select_related("user"), pk=request_id)
    item.delete()
    return {"detail": f"Closed the request from {_name(item.user)}."}
