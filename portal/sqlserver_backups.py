"""Native pre-migration backup of the portal DB on the SQL Server host."""
from datetime import datetime, timezone
from uuid import uuid4
from .application_database import assert_identity


def backup(connection, profile):
    assert_identity(connection, profile)
    with connection.cursor() as cursor:
        cursor.execute("SELECT CAST(SERVERPROPERTY('InstanceDefaultBackupPath') AS nvarchar(4000))")
        directory = cursor.fetchone()[0]
        if not directory:
            raise RuntimeError('На SQL Server не настроен InstanceDefaultBackupPath. Миграции остановлены.')
        separator = '/' if directory.startswith('/') else '\\'
        path = directory.rstrip('/\\') + separator + profile['database'] + '-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S') + '-' + uuid4().hex[:8] + '.bak'
        name = connection.ops.quote_name(profile['database'])
        cursor.execute('BACKUP DATABASE '+name+' TO DISK = %s WITH COPY_ONLY, CHECKSUM', [path])
        cursor.execute('RESTORE VERIFYONLY FROM DISK = %s WITH CHECKSUM', [path])
    return path
