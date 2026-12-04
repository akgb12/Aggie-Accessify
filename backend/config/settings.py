import os
import secrets
from pathlib import Path

import dj_database_url
from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
REPOSITORY_ROOT = BASE_DIR.parent
load_dotenv(REPOSITORY_ROOT / ".env")


def _env_bool(name: str, default: bool) -> bool:
    # Parse a boolean environment setting
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _env_list(name: str) -> list[str]:
    # Parse a comma separated environment setting
    values: list[str] = []
    for value in os.getenv(name, "").split(","):
        item = value.strip()
        if item:
            values.append(item)
    return values


def _repository_path(name: str, default: str) -> Path:
    # Resolve a path setting against the repository root
    value = Path(os.getenv(name) or default)
    if not value.is_absolute():
        value = REPOSITORY_ROOT / value
    return value.resolve()


def _secret_key(debug: bool) -> str:
    # Use the configured key or persist a random development key
    configured = os.getenv("DJANGO_SECRET_KEY")
    if configured:
        return configured
    if not debug:
        raise ImproperlyConfigured("DJANGO_SECRET_KEY is required when DJANGO_DEBUG is false")
    key_file = REPOSITORY_ROOT / ".cache" / "dev_secret_key"
    if key_file.is_file():
        return key_file.read_text(encoding="utf-8").strip()
    key_file.parent.mkdir(parents=True, exist_ok=True)
    key = secrets.token_urlsafe(50)
    key_file.write_text(key, encoding="utf-8")
    key_file.chmod(0o600)
    return key


DEBUG = _env_bool("DJANGO_DEBUG", True)
SECRET_KEY = _secret_key(DEBUG)
ALLOWED_HOSTS = ["localhost", "127.0.0.1", "testserver", *_env_list("DJANGO_ALLOWED_HOSTS")]

# Behind the deployment's web server, which ends HTTPS and says so in X-Forwarded-Proto. Only
# set this where that server is the sole way in, or a client could claim HTTPS itself.
BEHIND_PROXY = _env_bool("DJANGO_BEHIND_PROXY", False)
if BEHIND_PROXY:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# A secret the Cloudflare Worker sends with every request it passes on (wrangler secret put
# ORIGIN_KEY). When set, the API refuses requests without it; see config.middleware.
ORIGIN_KEY = os.getenv("ORIGIN_KEY", "").strip()

INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.auth",
    "django.contrib.sessions",
    "django.contrib.staticfiles",
    "corsheaders",
    "django_tasks_db",
    "accounts",
    "projects",
]

MIDDLEWARE = [
    "config.middleware.RequestIdMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "config.middleware.OriginKeyMiddleware",
    "config.middleware.ApiPolicyMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "ninja.compatibility.files.fix_request_files_middleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
TEMPLATES: list[dict[str, object]] = []
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

DATABASES = {
    "default": dj_database_url.config(
        default="postgres://localhost:5432/honors_thesis",
        conn_max_age=60,
        conn_health_checks=True,
    )
}
# A database that cannot be reached fails a request in seconds rather than holding it, and no
# single query may run long enough to tie up a server process. DB_STATEMENT_TIMEOUT_MS changes
# the limit; 0 leaves it out, for a database in front of which it is not accepted.
STATEMENT_TIMEOUT_MS = int(os.getenv("DB_STATEMENT_TIMEOUT_MS", "30000"))
DATABASES["default"].setdefault("OPTIONS", {})["connect_timeout"] = 5
if STATEMENT_TIMEOUT_MS:
    DATABASES["default"]["OPTIONS"]["options"] = f"-c statement_timeout={STATEMENT_TIMEOUT_MS}"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
USE_TZ = True
TIME_ZONE = "UTC"
LANGUAGE_CODE = "en-us"
STATIC_URL = "static/"

STORAGES = {
    "default": {
        "BACKEND": "storages.backends.s3.S3Storage",
        "OPTIONS": {
            "bucket_name": os.getenv("AWS_STORAGE_BUCKET_NAME", "honors-thesis"),
            "endpoint_url": os.getenv("AWS_S3_ENDPOINT_URL") or None,
            "access_key": os.getenv("AWS_ACCESS_KEY_ID") or None,
            "secret_key": os.getenv("AWS_SECRET_ACCESS_KEY") or None,
            "region_name": os.getenv("AWS_S3_REGION_NAME") or "us-east-1",
            "addressing_style": os.getenv("AWS_S3_ADDRESSING_STYLE") or "path",
            "signature_version": "s3v4",
            "file_overwrite": True,
            "querystring_auth": False,
        },
    },
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}

SCRATCH_DIR = _repository_path("SCRATCH_DIR", ".cache/scratch")

CORS_ALLOWED_ORIGINS = _env_list("CORS_ALLOWED_ORIGINS")
# The browser app signs in with a session cookie, so cross-origin calls must carry credentials
CORS_ALLOW_CREDENTIALS = True
CSRF_TRUSTED_ORIGINS = CORS_ALLOWED_ORIGINS

AUTH_USER_MODEL = "accounts.User"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 10},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
SESSION_COOKIE_AGE = 14 * 24 * 60 * 60
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
# The browser app reads the CSRF cookie to send it back as a header, so it stays readable

# Response headers: no type guessing, no framing, no referrer to other sites, and HTTPS only
# from the first visit on
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"
SECURE_HSTS_SECONDS = 0 if DEBUG else 365 * 24 * 60 * 60
# What `check --deploy` asks for that is settled elsewhere: Caddy and Cloudflare send plain HTTP
# on to HTTPS (a redirect here would break the container's own health check), and the site's
# parent domains are not ours to put under HSTS or on the preload list
SILENCED_SYSTEM_CHECKS = ["security.W005", "security.W008", "security.W021"]

# The editor saves pages of up to 5 MB as JSON; anything larger is refused before it is read
DATA_UPLOAD_MAX_MEMORY_SIZE = 6 * 1024 * 1024
# The app sends one file per upload; a request carrying many is refused before it is read
DATA_UPLOAD_MAX_NUMBER_FILES = 20
DATA_UPLOAD_MAX_NUMBER_FIELDS = 200

# Sign-in limits are counted here, in the database, so every server process sees the same
# counts (the table is made by accounts' migration 0005)
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.db.DatabaseCache",
        "LOCATION": "django_cache",
    }
}

TASKS = {
    "default": {
        "BACKEND": os.getenv(
            "DJANGO_TASK_BACKEND",
            "django_tasks_db.DatabaseBackend",
        ),
    }
}

# Everything goes to standard output, where the container keeps it
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "{asctime} {levelname} {name}: {message}", "style": "{"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "plain"}},
    "root": {"handlers": ["console"], "level": os.getenv("DJANGO_LOG_LEVEL", "WARNING")},
    # Each run the worker starts and finishes
    "loggers": {
        "django.tasks": {"level": "INFO"},
        "django_tasks_db": {"level": "INFO"},
    },
}
