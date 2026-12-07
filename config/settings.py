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

# Keep production data outside the application source tree. Chabokan deploys
# replace files under /app, so a production Permanent Path must not be a child of BASE_DIR.
persistent_root_setting = os.environ.get("DJANGO_PERSISTENT_ROOT", "").strip()
if not persistent_root_setting:
    if not DEBUG:
        raise ImproperlyConfigured(
            "DJANGO_PERSISTENT_ROOT must be set in production to an absolute "
            "Chabokan Permanent Path outside the application source directory."
        )
    PERSISTENT_ROOT = BASE_DIR / "persistent"
else:
    PERSISTENT_ROOT = Path(persistent_root_setting).expanduser()

if not PERSISTENT_ROOT.is_absolute():
    if not DEBUG:
        raise ImproperlyConfigured(
            "DJANGO_PERSISTENT_ROOT must be an absolute path in production."
        )
    PERSISTENT_ROOT = BASE_DIR / PERSISTENT_ROOT

PERSISTENT_ROOT = PERSISTENT_ROOT.resolve()

if not DEBUG:
    if PERSISTENT_ROOT.is_relative_to(BASE_DIR):
        raise ImproperlyConfigured(
            "DJANGO_PERSISTENT_ROOT must be outside the application source directory "
            "(BASE_DIR) in production."
        )
    if not PERSISTENT_ROOT.is_dir():
        raise ImproperlyConfigured(
            "DJANGO_PERSISTENT_ROOT must already exist as a mounted Chabokan Permanent Path "
            "in production."
        )
    if not os.access(PERSISTENT_ROOT, os.W_OK | os.X_OK):
        raise ImproperlyConfigured(
            "DJANGO_PERSISTENT_ROOT must be writable by the application process."
        )
else:
    PERSISTENT_ROOT.mkdir(parents=True, exist_ok=True)

DATABASE_DIR = PERSISTENT_ROOT / "database"
MEDIA_ROOT = PERSISTENT_ROOT / "media"
try:
    DATABASE_DIR.mkdir(parents=True, exist_ok=True)
    MEDIA_ROOT.mkdir(parents=True, exist_ok=True)
except OSError as exc:
    raise ImproperlyConfigured(
        "The configured DJANGO_PERSISTENT_ROOT must allow creating database and media directories."
    ) from exc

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
static_root_setting = os.environ.get("DJANGO_STATIC_ROOT", "").strip()
STATIC_ROOT = (
    Path(static_root_setting).expanduser()
    if static_root_setting
    else BASE_DIR / "staticfiles"
)
if not STATIC_ROOT.is_absolute():
    STATIC_ROOT = BASE_DIR / STATIC_ROOT
STATIC_ROOT = STATIC_ROOT.resolve()

MEDIA_URL = os.environ.get("DJANGO_MEDIA_URL", "/media/")

# Local uploads remain the default for development. Production can switch the
# default FileField storage to Arvan's S3-compatible Object Storage without
# changing the models or their existing upload_to paths.
MEDIA_STORAGE_BACKEND = os.environ.get(
    "DJANGO_MEDIA_STORAGE_BACKEND", "filesystem"
).strip().lower()
if MEDIA_STORAGE_BACKEND not in {"filesystem", "s3"}:
    raise ImproperlyConfigured(
        "DJANGO_MEDIA_STORAGE_BACKEND must be either 'filesystem' or 's3'."
    )

DIRECT_MEDIA_UPLOADS_ENABLED = env_bool(
    "DJANGO_DIRECT_MEDIA_UPLOADS", MEDIA_STORAGE_BACKEND == "s3"
)
if DIRECT_MEDIA_UPLOADS_ENABLED and MEDIA_STORAGE_BACKEND != "s3":
    raise ImproperlyConfigured(
        "Direct browser uploads require DJANGO_MEDIA_STORAGE_BACKEND=s3."
    )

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

AWS_STORAGE_BUCKET_NAME = os.environ.get("AWS_STORAGE_BUCKET_NAME", "").strip()
AWS_S3_ENDPOINT_URL = os.environ.get("AWS_S3_ENDPOINT_URL", "").strip()
AWS_S3_REGION_NAME = os.environ.get("AWS_S3_REGION_NAME", "").strip()
AWS_ACCESS_KEY_ID = os.environ.get("AWS_ACCESS_KEY_ID", "").strip()
AWS_SECRET_ACCESS_KEY = os.environ.get("AWS_SECRET_ACCESS_KEY", "").strip()
AWS_S3_ADDRESSING_STYLE = os.environ.get(
    "AWS_S3_ADDRESSING_STYLE", "path"
).strip()
AWS_S3_SIGNATURE_VERSION = "s3v4"
AWS_DEFAULT_ACL = os.environ.get("AWS_DEFAULT_ACL", "public-read").strip() or None
AWS_QUERYSTRING_AUTH = env_bool("AWS_QUERYSTRING_AUTH", False)
AWS_S3_CUSTOM_DOMAIN = os.environ.get("AWS_S3_CUSTOM_DOMAIN", "").strip() or None
AWS_S3_FILE_OVERWRITE = False
AWS_S3_OBJECT_PARAMETERS = {
    "CacheControl": "public, max-age=31536000, immutable",
}

if MEDIA_STORAGE_BACKEND == "s3":
    required_s3_settings = {
        "AWS_STORAGE_BUCKET_NAME": AWS_STORAGE_BUCKET_NAME,
        "AWS_S3_ENDPOINT_URL": AWS_S3_ENDPOINT_URL,
        "AWS_S3_REGION_NAME": AWS_S3_REGION_NAME,
        "AWS_ACCESS_KEY_ID": AWS_ACCESS_KEY_ID,
        "AWS_SECRET_ACCESS_KEY": AWS_SECRET_ACCESS_KEY,
    }
    missing_s3_settings = [
        name for name, value in required_s3_settings.items() if not value
    ]
    if missing_s3_settings:
        raise ImproperlyConfigured(
            "Arvan S3 storage is enabled but these settings are missing: "
            + ", ".join(missing_s3_settings)
        )
    if AWS_S3_ADDRESSING_STYLE not in {"path", "virtual"}:
        raise ImproperlyConfigured(
            "AWS_S3_ADDRESSING_STYLE must be either 'path' or 'virtual'."
        )

    default_storage_backend = "storages.backends.s3.S3Storage"
    default_storage_options = {
        "bucket_name": AWS_STORAGE_BUCKET_NAME,
        "endpoint_url": AWS_S3_ENDPOINT_URL,
        "region_name": AWS_S3_REGION_NAME,
        "access_key": AWS_ACCESS_KEY_ID,
        "secret_key": AWS_SECRET_ACCESS_KEY,
        "addressing_style": AWS_S3_ADDRESSING_STYLE,
        "signature_version": AWS_S3_SIGNATURE_VERSION,
        "default_acl": AWS_DEFAULT_ACL,
        "querystring_auth": AWS_QUERYSTRING_AUTH,
        "custom_domain": AWS_S3_CUSTOM_DOMAIN,
        "url_protocol": "https:",
        "file_overwrite": AWS_S3_FILE_OVERWRITE,
        "object_parameters": AWS_S3_OBJECT_PARAMETERS,
    }
else:
    default_storage_backend = os.environ.get(
        "DJANGO_DEFAULT_STORAGE_BACKEND",
        "django.core.files.storage.FileSystemStorage",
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
        "BACKEND": default_storage_backend,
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
USE_X_FORWARDED_HOST = env_bool("DJANGO_USE_X_FORWARDED_HOST", False)

# Enable only when the hosting provider's trusted reverse proxy overwrites
# X-Forwarded-Proto before forwarding requests to Django.
if env_bool("DJANGO_TRUST_X_FORWARDED_PROTO", False):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# فعال‌سازی Redirect و HSTS فقط پس از اطمینان از پیکربندی صحیح HTTPS در سرور.
SECURE_SSL_REDIRECT = env_bool("DJANGO_SECURE_SSL_REDIRECT", False)
SECURE_HSTS_SECONDS = int(os.environ.get("DJANGO_SECURE_HSTS_SECONDS", "0"))
SECURE_HSTS_INCLUDE_SUBDOMAINS = env_bool("DJANGO_SECURE_HSTS_INCLUDE_SUBDOMAINS", False)
SECURE_HSTS_PRELOAD = env_bool("DJANGO_SECURE_HSTS_PRELOAD", False)
