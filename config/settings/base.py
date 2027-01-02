"""
Base settings for Mera Hisaab.

Shared by all environments. Environment-specific settings live in
``dev.py`` and ``prod.py`` and import ``*`` from here.

All secrets and deployment-specific values are read from environment
variables (see ``.env.example``) so nothing sensitive is committed.
"""
from pathlib import Path

import environ

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
# config/settings/base.py -> config/settings -> config -> <project root>
BASE_DIR = Path(__file__).resolve().parent.parent.parent

# ---------------------------------------------------------------------------
# Environment
# ---------------------------------------------------------------------------
env = environ.Env(
    DJANGO_DEBUG=(bool, False),
    DJANGO_ALLOWED_HOSTS=(list, ["localhost", "127.0.0.1"]),
    USE_SQLITE=(bool, True),
)

# Read a .env file if present (never required in production containers).
_env_file = BASE_DIR / ".env"
if _env_file.exists():
    env.read_env(str(_env_file))

SECRET_KEY = env(
    "DJANGO_SECRET_KEY",
    default="dev-insecure-change-me-in-production-0000000000000000",
)

DEBUG = env("DJANGO_DEBUG")
ALLOWED_HOSTS = env("DJANGO_ALLOWED_HOSTS")

# ---------------------------------------------------------------------------
# Applications
# ---------------------------------------------------------------------------
DJANGO_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
]

# Third-party apps.
THIRD_PARTY_APPS = [
    "axes",  # login brute-force protection
    "anymail",  # HTTP-based email (Brevo) — works where outbound SMTP is blocked
]

# Local apps. Additional apps (products, sales, ...) are added per phase.
LOCAL_APPS = [
    "core",
    "accounts",
    "businesses",
    "products",
    "inventory",
    "customers",
    "payments",
    "sales",
    "suppliers",
    "purchases",
    "expenses",
]

INSTALLED_APPS = DJANGO_APPS + THIRD_PARTY_APPS + LOCAL_APPS

# ---------------------------------------------------------------------------
# Middleware
# ---------------------------------------------------------------------------
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    # Resolves the active tenant (business) for the request. Must run AFTER
    # AuthenticationMiddleware because it relies on request.user.
    "core.middleware.CurrentBusinessMiddleware",
    # Configurable CSP & Permissions-Policy headers (configured via env).
    "core.middleware.SecurityHeadersMiddleware",
    # django-axes must be the LAST middleware so it can see the final request.
    "axes.middleware.AxesMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                # Exposes current business + memberships + branding to all templates.
                "core.context_processors.branding",
                "core.context_processors.current_business",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------
# PostgreSQL is the target database. Supports standard DATABASE_URL (Render, Supabase, etc.)
# as well as individual POSTGRES_* vars, or USE_SQLITE=1 fallback.
if env("DATABASE_URL", default=""):
    DATABASES = {
        "default": env.db("DATABASE_URL")
    }
    DATABASES["default"]["CONN_MAX_AGE"] = env.int("POSTGRES_CONN_MAX_AGE", default=60)
elif env.bool("USE_SQLITE", default=False):
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": env("POSTGRES_DB", default="mera_hisaab"),
            "USER": env("POSTGRES_USER", default="mera_hisaab"),
            "PASSWORD": env("POSTGRES_PASSWORD", default="mera_hisaab"),
            "HOST": env("POSTGRES_HOST", default="localhost"),
            "PORT": env("POSTGRES_PORT", default="5432"),
            "CONN_MAX_AGE": env.int("POSTGRES_CONN_MAX_AGE", default=60),
        }
    }

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"


# ---------------------------------------------------------------------------
# Authentication
# ---------------------------------------------------------------------------
AUTH_USER_MODEL = "accounts.User"

AUTHENTICATION_BACKENDS = [
    # AxesStandaloneBackend must be FIRST so it can block locked-out users.
    "axes.backends.AxesStandaloneBackend",
    "django.contrib.auth.backends.ModelBackend",
]

LOGIN_URL = "accounts:login"
LOGIN_REDIRECT_URL = "core:dashboard"
LOGOUT_REDIRECT_URL = "accounts:login"

# ---------------------------------------------------------------------------
# Cache (Redis in prod if REDIS_URL is set, else in-memory for dev)
# ---------------------------------------------------------------------------
REDIS_URL = env("REDIS_URL", default="")
if REDIS_URL:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": REDIS_URL,
        }
    }
else:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "mera-hisaab-cache",
        }
    }

# ---------------------------------------------------------------------------
# django-axes — login brute-force protection
# ---------------------------------------------------------------------------
AXES_FAILURE_LIMIT = 5            # lock after 5 failed login attempts
AXES_COOLOFF_TIME = 0.25         # 0.25 hours = 15 minute lockout
AXES_RESET_ON_SUCCESS = True     # clear the counter on a successful login
AXES_LOCKOUT_CALLABLE = None
AXES_BEHIND_REVERSE_PROXY = True  # Render forwards the real client IP via proxy

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# ---------------------------------------------------------------------------
# Internationalization (English now, Hindi/Hinglish ready)
# ---------------------------------------------------------------------------
LANGUAGE_CODE = "en-us"
TIME_ZONE = "Asia/Kolkata"
USE_I18N = True
USE_TZ = True

LANGUAGES = [
    ("en", "English"),
    ("hi", "हिन्दी"),
]
LOCALE_PATHS = [BASE_DIR / "locale"]

# ---------------------------------------------------------------------------
# Static & media
# ---------------------------------------------------------------------------
STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"

# ---------------------------------------------------------------------------
# Storage (local filesystem in dev; Cloudflare R2 / S3 in prod if configured)
# ---------------------------------------------------------------------------
# When R2_BUCKET is set, user-uploaded media is stored on Cloudflare R2
# (S3-compatible, 10 GB free, zero egress). Without it, media falls back to the
# local filesystem (MEDIA_ROOT). Static files always use WhiteNoise.
R2_BUCKET = env("R2_BUCKET", default="")
if R2_BUCKET:
    STORAGES = {
        "default": {
            "BACKEND": "storages.backends.s3.S3Storage",
            "OPTIONS": {
                "bucket_name": R2_BUCKET,
                "endpoint_url": env("R2_ENDPOINT", default=""),
                "access_key": env("R2_ACCESS_KEY", default=""),
                "secret_key": env("R2_SECRET_KEY", default=""),
                "region_name": "auto",
                "file_overwrite": False,
                # R2 does not support S3 object ACLs — sending one makes every
                # upload fail, so disable ACLs entirely.
                "default_acl": None,
                # Serve clean, non-expiring public URLs (requires the bucket's
                # public access / custom domain to be enabled on Cloudflare).
                "querystring_auth": False,
                "custom_domain": env("R2_CUSTOM_DOMAIN", default=None),
            },
        },
        "staticfiles": {
            "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
        },
    }
else:
    STORAGES = {
        "default": {
            "BACKEND": "django.core.files.storage.FileSystemStorage",
        },
        "staticfiles": {
            "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
        },
    }

# ---------------------------------------------------------------------------
# Sessions & security defaults (hardened further in prod.py)
# ---------------------------------------------------------------------------
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
X_FRAME_OPTIONS = "DENY"
SECURE_REFERRER_POLICY = env(
    "SECURE_REFERRER_POLICY", default="strict-origin-when-cross-origin"
)

# Configurable admin URL path (defaults to "admin/" so dev/tests work out of the box;
# override via ADMIN_URL in production to hide /admin/ from automated scanners).
_raw_admin_url = env("ADMIN_URL", default="admin/").strip().lstrip("/") or "admin/"
ADMIN_URL = _raw_admin_url if _raw_admin_url.endswith("/") else f"{_raw_admin_url}/"

# Content-Security-Policy & Permissions-Policy (override or set empty in .env to disable).
CONTENT_SECURITY_POLICY = env(
    "CONTENT_SECURITY_POLICY",
    default=(
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline' https://checkout.razorpay.com; "
        "style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: https:; "
        "font-src 'self' data:; "
        "connect-src 'self' https://api.razorpay.com https://lumberjack.razorpay.com; "
        "frame-src 'self' https://api.razorpay.com https://checkout.razorpay.com; "
        "frame-ancestors 'none'; "
        "base-uri 'self'; "
        "form-action 'self'"
    ),
)
# `microphone=(self)` is required for AI Sahayak voice input (Web Speech API),
# and `camera=(self)` for scanning barcodes in the POS. The browser still asks
# the user for permission; this only stops the header from blocking the prompt
# outright. With `camera=()` the POS scanner fails with "Permissions policy
# violation: camera is not allowed in this document" and no prompt ever
# appears, which reads like a broken feature rather than a blocked one.
# Override via PERMISSIONS_POLICY to disable.
PERMISSIONS_POLICY = env(
    "PERMISSIONS_POLICY",
    default="camera=(self), microphone=(self), geolocation=()",
)

MESSAGE_STORAGE = "django.contrib.messages.storage.session.SessionStorage"

# Map Django message levels to Bootstrap alert classes.
from django.contrib.messages import constants as _messages  # noqa: E402

MESSAGE_TAGS = {
    _messages.DEBUG: "secondary",
    _messages.INFO: "info",
    _messages.SUCCESS: "success",
    _messages.WARNING: "warning",
    _messages.ERROR: "danger",
}

# ---------------------------------------------------------------------------
# Mera Hisaab branding (surfaced to templates + admin)
# ---------------------------------------------------------------------------
APP_NAME = "Mera Hisaab"
APP_TAGLINE = "Apni Dukaan, Apna Hisaab."

# ---------------------------------------------------------------------------
# Razorpay payment gateway (test keys in dev, live keys in prod)
# ---------------------------------------------------------------------------
# KEY_ID is safe to expose to the browser (Checkout needs it). SECRET and the
# WEBHOOK_SECRET must NEVER reach the frontend. All optional so the app runs
# without them — gateway features simply stay disabled until configured.
# ---------------------------------------------------------------------------
# AI Sahayak (natural-language assistant)
# ---------------------------------------------------------------------------
# How many past messages are replayed into the agent + rendered on page load.
# Keep it modest: every replayed turn costs tokens on the next request.
ASSISTANT_HISTORY_MESSAGES = env.int("ASSISTANT_HISTORY_MESSAGES", default=20)

# Hard cap on stored messages per (business, user); older ones are pruned so the
# table cannot grow without bound. Set to 0 to keep every message forever.
ASSISTANT_MAX_STORED_MESSAGES = env.int("ASSISTANT_MAX_STORED_MESSAGES", default=200)

# Capacity guards. One agent turn can hold a web worker for up to two minutes,
# so these keep the assistant from starving the rest of the app or running up
# an unbounded model bill. Set either to 0 to disable that guard.
# Concurrent turns across the whole app (counted in the shared cache):
ASSISTANT_MAX_CONCURRENT_TURNS = env.int("ASSISTANT_MAX_CONCURRENT_TURNS", default=2)
# Turns one business may start per minute:
ASSISTANT_RATE_LIMIT_PER_MINUTE = env.int("ASSISTANT_RATE_LIMIT_PER_MINUTE", default=12)

# Whether the assistant may actually reach the model. The test runner forces
# this off so a test can never spend real quota or depend on a live answer.
ASSISTANT_ALLOW_LIVE_CALLS = env.bool("ASSISTANT_ALLOW_LIVE_CALLS", default=True)

# Photo input (supplier bills, handwritten khata pages). Uploads are decoded,
# shrunk and re-encoded before they reach the model; set the size to 0 to turn
# photo input off entirely.
ASSISTANT_MAX_IMAGE_MB = env.int("ASSISTANT_MAX_IMAGE_MB", default=5)
ASSISTANT_IMAGE_MAX_DIMENSION = env.int("ASSISTANT_IMAGE_MAX_DIMENSION", default=1600)

# Test runner: blocks live agent calls for the whole suite.
TEST_RUNNER = "core.test_runner.NoLiveAgentTestRunner"

# Speech-recognition locales offered by the mic button, most preferred first.
# Set to an empty value to hide voice input entirely.
ASSISTANT_SPEECH_LANGS = [
    code.strip()
    for code in env.list("ASSISTANT_SPEECH_LANGS", default=["hi-IN", "en-IN"])
    if code.strip()
]

RAZORPAY_KEY_ID = env("RAZORPAY_KEY_ID", default="")
RAZORPAY_KEY_SECRET = env("RAZORPAY_KEY_SECRET", default="")
RAZORPAY_WEBHOOK_SECRET = env("RAZORPAY_WEBHOOK_SECRET", default="")
