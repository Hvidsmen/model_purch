"""Explicit portal storage profile; independent of the corporate DataWH connection."""
import json
from pathlib import Path
from django.core.exceptions import ImproperlyConfigured
from .sqlserver_trial_config import database_config, trial_name

PROFILE = 'portal-database.json'


def load(root):
    path = Path(root) / '.local' / PROFILE
    if not path.exists():
        return None
    try:
        profile = json.loads(path.read_text(encoding='utf-8-sig'))
        config(profile)
        return profile
    except (ValueError, KeyError, TypeError) as error:
        raise ImproperlyConfigured('Некорректный профиль базы портала; автоматический откат на SQLite запрещён.') from error


def config(profile):
    import re
    if not isinstance(profile, dict) or profile.get('engine') != 'mssql':
        raise ImproperlyConfigured('В профиле портала должен быть явно выбран mssql.')
    if not re.fullmatch('[0-9a-f]{32}', profile.get('run_id', '')):
        raise ImproperlyConfigured('Не задан идентификатор проверенного переноса.')
    if type(profile.get('trust_certificate', False)) is not bool:
        raise ImproperlyConfigured('trust_certificate должен быть логическим значением.')
    # Only independently marked portal destinations; never DataWH/system databases.
    trial_name(profile['database'])
    return database_config({
        'PORTAL_TRIAL_SERVER':profile['server'],
        'PORTAL_TRIAL_DATABASE':profile['database'],
        'PORTAL_TRIAL_DRIVER':profile.get('driver','ODBC Driver 17 for SQL Server'),
        'PORTAL_TRIAL_QUERY_TIMEOUT':str(profile.get('query_timeout',3600)),
        'PORTAL_TRIAL_TRUST_CERTIFICATE':'1' if profile.get('trust_certificate') else '0',
    })


def assert_identity(connection, profile):
    if connection.vendor != 'microsoft':
        raise ImproperlyConfigured('Профиль MSSQL не совпадает с подключением портала.')
    with connection.cursor() as cursor:
        cursor.execute("SELECT DB_NAME(), CAST(value AS nvarchar(100)) FROM sys.extended_properties WHERE class=0 AND name=%s", ['PortalSqliteTrialRun'])
        row = cursor.fetchone()
    if not row or row[0].casefold() != profile['database'].casefold() or row[1] != profile['run_id']:
        raise ImproperlyConfigured('База не соответствует проверенному переносу. Запуск запрещён.')


def validate_connection(sender, connection, **kwargs):
    """Guard every new default connection, including prepared-update starts."""
    from django.conf import settings
    if connection.alias != 'default' or not getattr(settings, 'PORTAL_APP_SQLSERVER', False):
        return
    try:
        assert_identity(connection, settings.PORTAL_APP_DATABASE)
    except Exception:
        connection.close()
        raise
