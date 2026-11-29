import json
import os
from pathlib import Path

from dotenv import load_dotenv

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def env_bool(name, default=False):
    """Read a boolean environment variable safely."""
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def env_list(name, default=""):
    """Read a comma-separated environment variable."""
    return [item.strip() for item in os.environ.get(name, default).split(",") if item.strip()]


DEBUG = env_bool("DJANGO_DEBUG", False)

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY")
if not SECRET_KEY:
    if not DEBUG:
        raise ImproperlyConfigured(
            "Set DJANGO_SECRET_KEY in the environment when DEBUG is disabled."
        )
    # Local-only fallback. Never use this key in a deployed environment.
    SECRET_KEY = "django-insecure-local-development-only-change-before-deploy"

ALLOWED_HOSTS = env_list(
    "DJANGO_ALLOWED_HOSTS",
    "localhost,127.0.0.1,[::1]",
)
CSRF_TRUSTED_ORIGINS = env_list("DJANGO_CSRF_TRUSTED_ORIGINS")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.sitemaps",
    "django.contrib.humanize",
    "listings.apps.ListingsConfig",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "listings.context_processors.site_context",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# Store the SQLite database and uploaded files outside the deployable source tree.
# On Chabokan, configure this directory as a Permanent Path. If the platform
# mounts persistent storage elsewhere, set DJANGO_PERSISTENT_ROOT to that path.
persistent_root_setting = os.environ.get("DJANGO_PERSISTENT_ROOT", "").strip()
PERSISTENT_ROOT = (
    Path(persistent_root_setting).expanduser()
    if persistent_root_setting
    else BASE_DIR / "persistent"
)
if not PERSISTENT_ROOT.is_absolute():
    PERSISTENT_ROOT = BASE_DIR / PERSISTENT_ROOT
PERSISTENT_ROOT = PERSISTENT_ROOT.resolve()

DATABASE_DIR = PERSISTENT_ROOT / "database"
DATABASE_DIR.mkdir(parents=True, exist_ok=True)

MEDIA_ROOT = PERSISTENT_ROOT / "media"
MEDIA_ROOT.mkdir(parents=True, exist_ok=True)

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": DATABASE_DIR / "db.sqlite3",
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# بومی‌سازی
LANGUAGE_CODE = "fa-ir"
TIME_ZONE = "Asia/Tehran"
USE_I18N = True
USE_TZ = True

# فایل‌های استاتیک و رسانه
STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

MEDIA_URL = "/media/"

# File storage is configurable without changing model fields. The default is
# local FileSystemStorage; an S3-compatible backend can be selected later by
# setting DJANGO_DEFAULT_STORAGE_BACKEND and its JSON OPTIONS.
try:
    default_storage_options = json.loads(
        os.environ.get("DJANGO_DEFAULT_STORAGE_OPTIONS", "{}")
    )
except json.JSONDecodeError as exc:
    raise ImproperlyConfigured(
        "DJANGO_DEFAULT_STORAGE_OPTIONS must contain valid JSON."
    ) from exc

if not isinstance(default_storage_options, dict):
    raise ImproperlyConfigured(
        "DJANGO_DEFAULT_STORAGE_OPTIONS must be a JSON object."
    )

try:
    cache_options = json.loads(os.environ.get("DJANGO_CACHE_OPTIONS", "{}"))
except json.JSONDecodeError as exc:
    raise ImproperlyConfigured("DJANGO_CACHE_OPTIONS must contain valid JSON.") from exc

if not isinstance(cache_options, dict):
    raise ImproperlyConfigured("DJANGO_CACHE_OPTIONS must be a JSON object.")

CACHES = {
    "default": {
        "BACKEND": os.environ.get(
            "DJANGO_CACHE_BACKEND",
            "django.core.cache.backends.locmem.LocMemCache",
        ),
        "LOCATION": os.environ.get("DJANGO_CACHE_LOCATION", "realestate-local-cache"),
        "OPTIONS": cache_options,
    }
}

CONTACT_SUBMISSION_LIMIT = int(os.environ.get("DJANGO_CONTACT_SUBMISSION_LIMIT", "5"))
CONTACT_SUBMISSION_WINDOW_SECONDS = int(
    os.environ.get("DJANGO_CONTACT_SUBMISSION_WINDOW_SECONDS", "900")
)
if CONTACT_SUBMISSION_LIMIT < 1 or CONTACT_SUBMISSION_WINDOW_SECONDS < 1:
    raise ImproperlyConfigured(
        "Contact submission rate-limit settings must be positive integers."
    )


STORAGES = {
    "default": {
        "BACKEND": os.environ.get(
            "DJANGO_DEFAULT_STORAGE_BACKEND",
            "django.core.files.storage.FileSystemStorage",
        ),
        "OPTIONS": default_storage_options,
    },
    "staticfiles": {
        "BACKEND": os.environ.get(
            "DJANGO_STATICFILES_STORAGE_BACKEND",
            "django.contrib.staticfiles.storage.StaticFilesStorage",
        ),
    },
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Keep small uploads in memory; larger video uploads are streamed to temporary files.
FILE_UPLOAD_MAX_MEMORY_SIZE = 8 * 1024 * 1024
DATA_UPLOAD_MAX_MEMORY_SIZE = 2 * 1024 * 1024
DATA_UPLOAD_MAX_NUMBER_FIELDS = 1000

# امنیت کوکی‌ها در حالت production؛ در توسعه محلی نیازی به HTTPS نیست.
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"

# فعال‌سازی Redirect و HSTS فقط پس از اطمینان از پیکربندی صحیح HTTPS در سرور.
SECURE_SSL_REDIRECT = env_bool("DJANGO_SECURE_SSL_REDIRECT", False)
SECURE_HSTS_SECONDS = int(os.environ.get("DJANGO_SECURE_HSTS_SECONDS", "0"))
SECURE_HSTS_INCLUDE_SUBDOMAINS = env_bool("DJANGO_SECURE_HSTS_INCLUDE_SUBDOMAINS", False)
SECURE_HSTS_PRELOAD = env_bool("DJANGO_SECURE_HSTS_PRELOAD", False)
