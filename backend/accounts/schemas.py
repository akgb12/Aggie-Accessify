from datetime import datetime
from decimal import Decimal
from typing import Literal

from ninja import Schema
from pydantic import Field


class PreferencesSchema(Schema):
    default_effort: Literal["low", "medium", "high"] = "medium"
    show_demo_options: bool = False
    # How the app looks: following the computer's settings unless the person chooses
    theme: Literal["system", "light", "dark"] = "system"
    text_size: Literal["default", "large", "larger"] = "default"
    contrast: Literal["system", "standard", "more"] = "system"


class UserSchema(Schema):
    id: int
    username: str
    email: str | None
    first_name: str
    last_name: str
    role: Literal["user", "admin"]
    preferences: PreferencesSchema
    created_at: datetime


class RegisterDetailsSchema(Schema):
    # Everything sign-up asks for before the access code; checked on its own first
    username: str = Field(min_length=1, max_length=64)
    email: str = Field(min_length=1, max_length=254)
    first_name: str = Field(min_length=1, max_length=80)
    last_name: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=256)
    confirm_password: str = Field(min_length=1, max_length=256)


class RegisterSchema(RegisterDetailsSchema):
    access_code: str = Field(min_length=1, max_length=64)


class FieldErrorSchema(Schema):
    # A problem with what was typed, naming the field it is about when there is one
    detail: str
    field: str | None = None


class LoginSchema(Schema):
    # A TAMU username or the account's email address
    username: str = Field(min_length=1, max_length=254)
    password: str = Field(min_length=1, max_length=256)


class ResetRequestSchema(Schema):
    username: str = Field(min_length=1, max_length=254)


class PasswordResetSchema(Schema):
    username: str = Field(min_length=1, max_length=254)
    code: str = Field(min_length=1, max_length=64)
    new_password: str = Field(min_length=1, max_length=256)
    confirm_password: str = Field(min_length=1, max_length=256)


class UsageRequestSchema(Schema):
    amount_usd: Decimal = Field(gt=0, le=500, decimal_places=2)


class ProfileUpdateSchema(Schema):
    first_name: str | None = Field(default=None, min_length=1, max_length=80)
    last_name: str | None = Field(default=None, min_length=1, max_length=80)
    preferences: PreferencesSchema | None = None


class PasswordChangeSchema(Schema):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=1, max_length=256)
    confirm_password: str = Field(min_length=1, max_length=256)


class PasswordConfirmSchema(Schema):
    password: str = Field(min_length=1, max_length=256)


class UsageSchema(Schema):
    projects: int
    runs: int
    succeeded_runs: int
    input_tokens: int
    output_tokens: int
    cost_usd: float
    cost_usd_this_month: float
    # The account's hard limit on model spend, what it has spent in total (runs in deleted
    # projects included), and what is left once running runs are allowed for
    limit_usd: float
    spent_usd: float
    remaining_usd: float
    # An open request for more, if there is one
    requested_usd: float | None
    requested_at: datetime | None


class MessageSchema(Schema):
    detail: str


class AdminOverviewSchema(Schema):
    # The shared model key: what an admin says it holds, what runs have cost, what is left, and
    # what the accounts could still spend between them
    budget_usd: float
    spent_usd: float
    left_usd: float
    allowances_left_usd: float
    accounts: int
    admins: int
    open_requests: int
    active_codes: int


class BudgetSchema(Schema):
    budget_usd: Decimal = Field(ge=0, le=100000, decimal_places=2)


class AdminUserSchema(Schema):
    id: int
    username: str
    email: str | None
    first_name: str
    last_name: str
    role: Literal["user", "admin"]
    limit_usd: float
    spent_usd: float
    remaining_usd: float
    created_at: datetime
    last_login: datetime | None


class RoleSchema(Schema):
    role: Literal["user", "admin"]


class AddUsageSchema(Schema):
    add_usd: Decimal = Field(gt=0, le=1000, decimal_places=2)


class AccessCodeSchema(Schema):
    id: int
    code: str
    created_at: datetime
    expires_at: datetime
    created_by: str | None


class ResetCodeSchema(Schema):
    code: str
    expires_at: datetime
    detail: str


class AccountRequestSchema(Schema):
    id: int
    kind: Literal["usage", "password_reset"]
    amount_usd: float | None
    created_at: datetime
    user: AdminUserSchema
