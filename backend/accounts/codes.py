import re
import secrets
from datetime import datetime, timedelta

from django.contrib.auth.hashers import check_password, make_password
from django.utils import timezone

from accounts.models import (
    ACCESS_CODE_DAYS,
    RESET_CODE_HOURS,
    AccessCode,
    PasswordResetCode,
    User,
)

# Letters and digits that cannot be mistaken for one another when read aloud or copied by hand
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
CODE_GROUPS = 3
CODE_GROUP_LENGTH = 4

EMAIL_PATTERN = re.compile(r"^[^@\s]+@([a-z0-9-]+\.)+[a-z]{2,}$")
UNIVERSITY_DOMAIN = "tamu.edu"


def new_code() -> str:
    # Twelve characters in three groups, such as K7QM-X2RD-9TPA: about 59 bits, so guessing one
    # is hopeless
    groups = (
        "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_GROUP_LENGTH))
        for _ in range(CODE_GROUPS)
    )
    return "-".join(groups)


def normalize_code(typed: str) -> str:
    # Accept a code however it was typed: any case, with or without dashes or spaces
    letters = re.sub(r"[^A-Za-z0-9]", "", typed).upper()
    size = CODE_GROUP_LENGTH
    return "-".join(letters[i : i + size] for i in range(0, len(letters), size))


def email_problem(email: str) -> str | None:
    # Only Texas A&M addresses: tamu.edu itself or any of its subdomains
    if not EMAIL_PATTERN.match(email):
        return "Enter your email address, such as netid@tamu.edu."
    domain = email.rsplit("@", 1)[1]
    if domain != UNIVERSITY_DOMAIN and not domain.endswith(f".{UNIVERSITY_DOMAIN}"):
        return "Use your Texas A&M email address, one that ends in tamu.edu."
    return None


def access_code_expiry(code: AccessCode) -> datetime:
    return code.created_at + timedelta(days=ACCESS_CODE_DAYS)


def drop_expired_access_codes() -> None:
    # A code nobody used in time stops working and leaves the list
    AccessCode.objects.filter(
        created_at__lt=timezone.now() - timedelta(days=ACCESS_CODE_DAYS)
    ).delete()


def make_reset_code(user: User) -> tuple[str, datetime]:
    # A new one-time code for this account, replacing any earlier one
    code = new_code()
    reset, _ = PasswordResetCode.objects.update_or_create(
        user=user, defaults={"code_hash": make_password(code)}
    )
    return code, reset.created_at + timedelta(hours=RESET_CODE_HOURS)


def reset_code_matches(user: User, typed: str) -> bool:
    # True for this account's current, unexpired reset code
    reset = PasswordResetCode.objects.filter(user=user).first()
    if reset is None:
        return False
    if reset.created_at < timezone.now() - timedelta(hours=RESET_CODE_HOURS):
        reset.delete()
        return False
    return check_password(normalize_code(typed), reset.code_hash)
