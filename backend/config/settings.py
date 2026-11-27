"""Réglages de la galerie. Tout se configure par variables d'environnement (voir deploy/gallery.env.example)."""
import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")
env = lambda k, d=None: os.environ.get(k, d)

DEBUG = env("GALLERY_DEBUG", "0") == "1"
SECRET_KEY = env("GALLERY_SECRET_KEY") or ("dev-only-insecure-key" if DEBUG else None)
if not SECRET_KEY:
    raise RuntimeError("GALLERY_SECRET_KEY doit être défini (voir gallery.env.example)")

ALLOWED_HOSTS = [h for h in env("GALLERY_ALLOWED_HOSTS", "photos.costadoat.fr").split(",") if h]
CSRF_TRUSTED_ORIGINS = [f"https://{h}" for h in ALLOWED_HOSTS if h not in ("localhost", "127.0.0.1")]

INSTALLED_APPS = [
    "django.contrib.auth", "django.contrib.contenttypes", "django.contrib.sessions", "gallery",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
]
ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --- Emplacements -----------------------------------------------------------
# PHOTOS_ROOT contient « albums/ » (dossiers datés) et « telephones/<compte>/ » (Syncthing).
# Les originaux n'y sont jamais modifiés. DATA_DIR contient miniatures, aperçus, vidéos converties.
PHOTOS_ROOT = Path(env("GALLERY_PHOTOS_ROOT", "/photos"))
DATA_DIR = Path(env("GALLERY_DATA_DIR", "/var/lib/gallery"))
ALBUMS_DIR, PHONES_DIR = "albums", "telephones"
USE_XACCEL = env("GALLERY_XACCEL", "0" if DEBUG else "1") == "1"

# --- Base de données --------------------------------------------------------
if env("GALLERY_DB", "mysql") == "sqlite":
    DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": env("GALLERY_SQLITE", str(BASE_DIR / "db.sqlite3"))}}
else:
    DATABASES = {"default": {
        "ENGINE": "django.db.backends.mysql", "NAME": env("GALLERY_DB_NAME", "gallery"),
        "USER": env("GALLERY_DB_USER", "gallery"), "PASSWORD": env("GALLERY_DB_PASSWORD", ""),
        "HOST": env("GALLERY_DB_HOST", "localhost"), "OPTIONS": {"charset": "utf8mb4"},
        "CONN_MAX_AGE": 60,
    }}

CACHES = {"default": {"BACKEND": "django.core.cache.backends.filebased.FileBasedCache",
                      "LOCATION": str(DATA_DIR / "cache")}}

LANGUAGE_CODE = "fr-fr"
TIME_ZONE = "Europe/Paris"
USE_TZ = True

# --- Sessions / sécurité ----------------------------------------------------
SESSION_COOKIE_AGE = 60 * 60 * 24 * 30
SESSION_COOKIE_SAMESITE = "Lax"
if not DEBUG:
    SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = True
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_CONTENT_TYPE_NOSNIFF = True
PASSWORD_HASHERS = ["django.contrib.auth.hashers.PBKDF2PasswordHasher"]
AUTH_PASSWORD_VALIDATORS = [{"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
                             "OPTIONS": {"min_length": 8}}]

# --- Mail (réinitialisation de mot de passe) : smtp.free.fr comme sur l'ancien site ---------
EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
EMAIL_HOST = env("GALLERY_EMAIL_HOST", "smtp.free.fr")
EMAIL_PORT = int(env("GALLERY_EMAIL_PORT", "25"))
EMAIL_HOST_USER = env("GALLERY_EMAIL_USER", "")
EMAIL_HOST_PASSWORD = env("GALLERY_EMAIL_PASSWORD", "")
EMAIL_USE_TLS = env("GALLERY_EMAIL_TLS", "0") == "1"
EMAIL_USE_SSL = env("GALLERY_EMAIL_SSL", "0") == "1"
DEFAULT_FROM_EMAIL = env("GALLERY_EMAIL_FROM", "galerie@costadoat.fr")
SITE_URL = env("GALLERY_SITE_URL", "https://photos.costadoat.fr")

# --- Géocodage (Nominatim) : l'usage exige un contact dans le User-Agent -----
NOMINATIM_CONTACT = env("GALLERY_CONTACT", "contact@costadoat.fr")

THUMB_SIZE, PREVIEW_SIZE = 480, 1920
RECENT_FILE_SECONDS = 60  # un fichier modifié depuis moins longtemps est ignoré (copie en cours)

_auth_log = env("GALLERY_AUTH_LOG")  # lu par fail2ban (deploy/fail2ban)
LOGGING = {
    "version": 1, "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "%(asctime)s %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler"},
                 "auth": {"class": "logging.FileHandler", "filename": _auth_log, "formatter": "plain"} if _auth_log
                         else {"class": "logging.NullHandler"}},
    "loggers": {"gallery": {"handlers": ["console"], "level": "INFO"},
                "gallery.auth": {"handlers": ["auth"], "level": "INFO", "propagate": False}},
}
