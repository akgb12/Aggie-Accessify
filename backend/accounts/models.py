from decimal import Decimal

from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.db import models

DEFAULT_PREFERENCES: dict[str, object] = {
    "default_effort": "medium",
    "show_demo_options": False,
    "theme": "system",
    "text_size": "default",
    "contrast": "system",
}

# Every new account may spend this much on model calls over its lifetime; the limit does not
# reset, and an admin can add to it
DEFAULT_USAGE_LIMIT_USD = Decimal("15.00")

# An unused access code stops working after this many days, and a reset code after these hours
ACCESS_CODE_DAYS = 14
RESET_CODE_HOURS = 72


def default_preferences() -> dict[str, object]:
    # A fresh copy so accounts never share one dict
    return dict(DEFAULT_PREFERENCES)


class UserManager(BaseUserManager["User"]):
    def create_user(self, username: str, password: str | None = None, **fields: object) -> "User":
        # Usernames are stored lowercase so "AKanji" and "akanji" are one account
        user = self.model(username=username.strip().lower(), **fields)
        user.set_password(password)
        user.save(using=self._db)
        return user


class User(AbstractBaseUser):
    class Role(models.TextChoices):
        USER = "user", "User"
        # Sees the admin dashboard: accounts, access codes, requests and the key's budget
        ADMIN = "admin", "Admin"

    # TAMU username for now; becomes the SSO identity once SAML/OIDC is approved
    username = models.CharField(max_length=32, unique=True)
    # A tamu.edu address, stored lowercase. Accounts made before sign-up asked for it have none.
    email = models.EmailField(max_length=254, unique=True, null=True, blank=True)
    first_name = models.CharField(max_length=80)
    last_name = models.CharField(max_length=80)
    role = models.CharField(max_length=16, choices=Role.choices, default=Role.USER)
    preferences = models.JSONField(default=default_preferences)
    # A hard cap on model spend, and what the account has spent. Spend is kept here rather
    # than summed from runs, so deleting projects does not give the money back.
    usage_limit_usd = models.DecimalField(
        max_digits=10, decimal_places=2, default=DEFAULT_USAGE_LIMIT_USD
    )
    spent_usd = models.DecimalField(max_digits=12, decimal_places=6, default=Decimal(0))
    created_at = models.DateTimeField(auto_now_add=True)

    objects = UserManager()

    USERNAME_FIELD = "username"
    REQUIRED_FIELDS = ["first_name", "last_name"]

    def get_full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()

    @property
    def is_admin(self) -> bool:
        return self.role == self.Role.ADMIN


class AccessCode(models.Model):
    # One code lets one person make an account. Using it deletes it, and so does age
    # (ACCESS_CODE_DAYS), so the list holds only codes that still work.
    code = models.CharField(max_length=32, unique=True)
    created_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class AccountRequest(models.Model):
    # Something an account asks an admin for. Handling it, either way, deletes it.
    class Kind(models.TextChoices):
        USAGE = "usage", "More usage"
        PASSWORD_RESET = "password_reset", "Password reset"

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="requests")
    kind = models.CharField(max_length=32, choices=Kind.choices)
    # For more usage: how much the person asked for
    amount_usd = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    created_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["created_at"]
        constraints = [
            # One open request of each kind per account; asking again updates it
            models.UniqueConstraint(fields=["user", "kind"], name="one_open_request_per_kind")
        ]


class PasswordResetCode(models.Model):
    # A one-time code an admin made for an account that forgot its password; only its hash is
    # kept, so the admin sees the code once, when it is made
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="reset_code")
    code_hash = models.CharField(max_length=128)
    created_at = models.DateTimeField(auto_now=True)


class KeyBudget(models.Model):
    # The one model API key every account spends from: what an admin says it holds, and what
    # every run has cost, kept here so deleting projects or accounts does not hide spending
    budget_usd = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal(0))
    spent_usd = models.DecimalField(max_digits=12, decimal_places=6, default=Decimal(0))

    @classmethod
    def load(cls) -> "KeyBudget":
        budget, _ = cls.objects.get_or_create(pk=1)
        return budget
