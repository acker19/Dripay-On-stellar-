from pathlib import Path

from cryptography.fernet import Fernet
from django.core.exceptions import ImproperlyConfigured

from .settings_base import *

SECRET_KEY = env("DJANGO_SECRET_KEY", default="")
DEBUG = env.bool("DEBUG", default=False)
DEMO_MODE = env.bool("DEMO_MODE", default=False)
KYB_AUTO_APPROVE = env.bool("KYB_AUTO_APPROVE", default=False)
ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=[])
CSRF_TRUSTED_ORIGINS = env.list("CSRF_TRUSTED_ORIGINS", default=[])

if DEBUG:
    raise ImproperlyConfigured("DEBUG must be false in production.")
if not SECRET_KEY or SECRET_KEY == "django-insecure-dev-only":
    raise ImproperlyConfigured("DJANGO_SECRET_KEY must be configured in production.")
if not ALLOWED_HOSTS or not CSRF_TRUSTED_ORIGINS:
    raise ImproperlyConfigured("ALLOWED_HOSTS and CSRF_TRUSTED_ORIGINS must be configured in production.")
if not env("DATABASE_URL", default="").startswith(("postgres://", "postgresql://")):
    raise ImproperlyConfigured("Production requires DATABASE_URL to point to PostgreSQL.")
if not KEYVAULT_FERNET_KEY:
    raise ImproperlyConfigured("KEYVAULT_FERNET_KEY must be configured in production.")
try:
    Fernet(KEYVAULT_FERNET_KEY.encode())
except (TypeError, ValueError) as exc:
    raise ImproperlyConfigured("KEYVAULT_FERNET_KEY must be a valid Fernet key.") from exc
if not WEBHOOK_SECRET:
    raise ImproperlyConfigured("WEBHOOK_SECRET must be configured in production.")
if USE_S3:
    if not all((AWS_STORAGE_BUCKET_NAME, AWS_S3_REGION_NAME, AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY)):
        raise ImproperlyConfigured("S3 media storage requires a private bucket and complete credentials.")
else:
    persistent_media_root = env("MEDIA_ROOT", default="")
    if not persistent_media_root or not Path(persistent_media_root).is_absolute():
        raise ImproperlyConfigured("Production without S3 requires MEDIA_ROOT on a persistent disk.")
    MEDIA_ROOT = Path(persistent_media_root)
    MEDIA_ROOT.mkdir(parents=True, exist_ok=True)
if not DEMO_MODE and not all(
    (
        ISSUER_PUBLIC,
        ISSUER_SECRET,
        FEE_SOURCE_PUBLIC,
        FEE_SOURCE_SECRET,
        LIQUIDITY_PUBLIC,
        LIQUIDITY_SECRET,
    )
):
    raise ImproperlyConfigured("Live testnet account credentials must be configured.")

SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_SSL_REDIRECT = env.bool("SECURE_SSL_REDIRECT", default=True)
SECURE_HSTS_SECONDS = 31536000
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
