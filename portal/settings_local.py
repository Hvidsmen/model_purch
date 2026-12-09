from .local_config import database_path
"""Local/cloud development without corporate database access."""
from .settings import *  # noqa: F403

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': database_path(BASE_DIR),
        # Acquire the writer lock before reading inside atomic() to avoid
        # SQLite's immediate read-to-write upgrade failures under contention.
        'OPTIONS': {'timeout': 30, 'transaction_mode': 'IMMEDIATE'},
    }
}
# An absent profile retains the existing SQLite configuration and fallback file.
from .application_database import load as load_application_database, config as application_database_config
PORTAL_APP_DATABASE = load_application_database(BASE_DIR)
PORTAL_APP_SQLSERVER = PORTAL_APP_DATABASE is not None
if PORTAL_APP_SQLSERVER:
    DATABASES = {'default': application_database_config(PORTAL_APP_DATABASE)}
    DATABASE_CONNECTION_POOLING = False

MS_SQL_CONN_STR = os.environ.get('MS_SQL_CONN_STR') or None
ENABLE_LEGACY_DASH = False

MEDIA_ROOT = BASE_DIR / '.local' / 'media'

# Generated assets must not dirty the checkout and block scheduled Git updates.
STATIC_ROOT = BASE_DIR / ".local" / "static"
