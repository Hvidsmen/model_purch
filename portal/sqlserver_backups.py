"""One verified portal migration backup; separate from administrator backups."""
import json
import logging
import re
from contextlib import contextmanager
from uuid import uuid4
from .application_database import assert_identity

STATE = 'PortalMigrationBackupState'
TOKEN = re.compile(r'[0-9a-f]{32}\Z')
FILE = 'backup.bak'
logger = logging.getLogger(__name__)


def _drain(cursor):
    # BACKUP/RESTORE may finish through subsequent ODBC result sets.
    while cursor.nextset():
        pass


def _query(cursor, sql, params=()):
    cursor.execute(sql, params)
    while cursor.description is None:
        if not cursor.nextset():
            raise RuntimeError('SQL Server не вернул ожидаемый результат проверки бекапа.')
    rows = cursor.fetchall()
    _drain(cursor)
    return rows


def _execute(cursor, sql, params=()):
    cursor.execute(sql, params)
    _drain(cursor)


@contextmanager
def _lock(cursor, database):
    resource = 'PortalMigrationBackup:' + database.casefold()
    rows = _query(cursor, "DECLARE @r int; EXEC @r=sys.sp_getapplock @Resource=%s, @LockMode=N'Exclusive', @LockOwner=N'Session', @LockTimeout=0; SELECT @r", [resource])
    if not rows or rows[0][0] < 0:
        raise RuntimeError('Уже выполняется создание резервной копии этой базы портала.')
    try:
        yield
    finally:
        _execute(cursor, "EXEC sys.sp_releaseapplock @Resource=%s, @LockOwner=N'Session'", [resource])


def _join(directory, name):
    separator = '/' if directory.startswith('/') else '\\'
    return directory.rstrip('/\\') + separator + name


def _state(cursor, root):
    rows = _query(cursor, "SELECT CAST(value AS nvarchar(3750)) FROM sys.extended_properties WHERE class=0 AND name=%s", [STATE])
    if not rows:
        return {'format':1, 'root':root, 'current':None, 'pending':[]}
    try:
        value = json.loads(rows[0][0])
        if (set(value) != {'format','root','current','pending'} or type(value.get('format')) is not int
                or value['format'] != 1 or value.get('root') != root
                or not isinstance(value.get('pending'), list) or len(value['pending']) > 32
                or value.get('current') is not None and not TOKEN.fullmatch(value['current'])):
            raise ValueError()
        tokens = [*value['pending'], *([value['current']] if value.get('current') else [])]
        if any(not isinstance(token,str) or not TOKEN.fullmatch(token) for token in tokens) or len(tokens) != len(set(tokens)):
            raise ValueError()
        return value
    except (ValueError,TypeError,AttributeError):
        raise RuntimeError('Состояние ротации бекапов повреждено или каталог SQL Server изменился. Автоматическое удаление запрещено.') from None


def _save(cursor, value):
    text = json.dumps(value, ensure_ascii=False, separators=(',',':'))
    if len(text.encode('utf-16-le')) > 7500:
        raise RuntimeError('Превышен размер журнала ротации бекапов. Требуется проверка каталога.')
    _execute(cursor, "IF EXISTS (SELECT 1 FROM sys.extended_properties WHERE class=0 AND name=%s) EXEC sys.sp_updateextendedproperty @name=%s, @value=%s; ELSE EXEC sys.sp_addextendedproperty @name=%s, @value=%s", [STATE,STATE,text,STATE,text])


def _ensure_directory(cursor, path, *, fresh=False):
    rows = _query(cursor, "DECLARE @p TABLE (file_exists int, is_directory int, parent_exists int); INSERT INTO @p EXEC master.sys.xp_fileexist %s; SELECT file_exists, is_directory FROM @p", [path])
    if not rows:
        raise RuntimeError('Не удалось проверить каталог резервной копии на SQL Server.')
    file_exists, is_directory = rows[0]
    if file_exists or fresh and is_directory:
        raise RuntimeError('Путь новой резервной копии уже занят. Перезапись запрещена.')
    if not is_directory:
        _execute(cursor, 'EXEC master.sys.xp_create_subdir %s', [path])


def _files(cursor, folder):
    rows = _query(cursor, "DECLARE @f TABLE (name nvarchar(512), depth int, is_file bit); INSERT INTO @f EXEC master.sys.xp_dirtree %s, 1, 1; SELECT name FROM @f WHERE is_file=1", [folder])
    return [row[0] for row in rows]


def _preflight_cleanup(cursor, folder):
    # This is a newly created UUID directory, before BACKUP writes any file.
    # Exercise SQL Server's cleanup API/permissions without risking a backup.
    if _files(cursor, folder):
        raise RuntimeError('Новый каталог бекапа не пуст. Перезапись и очистка запрещены.')
    _execute(cursor, "EXEC master.sys.xp_delete_file 0, %s, N'bak', N'2099-12-31T23:59:59', 0", [folder])


def _remove_owned(cursor, root, token, current):
    # Never accept arbitrary paths, globs, shared backup folders or the new copy.
    if not TOKEN.fullmatch(token) or token == current:
        raise RuntimeError('Недопустимый путь удаления резервной копии.')
    folder = _join(root, token)
    files = _files(cursor, folder)
    if any(name.casefold().endswith('.bak') and name != FILE for name in files):
        raise RuntimeError('В каталоге копии есть посторонние бекапы; удаление запрещено.')
    if FILE not in files:
        return  # Already removed by an earlier interrupted cleanup.
    # xp_delete_file works on a directory, so each owned copy gets a private
    # UUID directory with exactly one .bak. No recursion, no administrator folder.
    _execute(cursor, "EXEC master.sys.xp_delete_file 0, %s, N'bak', N'2099-12-31T23:59:59', 0", [folder])
    if FILE in _files(cursor, folder):
        raise RuntimeError('SQL Server не удалил предыдущий бекап портала. Проверьте права на xp_delete_file и каталог.')


def backup(connection, profile):
    if not connection.get_autocommit():
        raise RuntimeError('BACKUP DATABASE нельзя выполнять внутри транзакции.')
    assert_identity(connection, profile)
    with connection.cursor() as cursor:
        with _lock(cursor, profile['database']):
            rows = _query(cursor, "SELECT CAST(SERVERPROPERTY('InstanceDefaultBackupPath') AS nvarchar(4000))")
            directory = rows[0][0] if rows else None
            if not directory:
                raise RuntimeError('На SQL Server не настроен InstanceDefaultBackupPath. Миграции остановлены.')
            root = _join(directory, 'PortalMigrationBackups-' + profile['database'])
            state = _state(cursor, root)
            if len(state['pending']) >= 32:
                raise RuntimeError('Не удалены предыдущие бекапы портала. Требуется исправить права очистки.')
            token = uuid4().hex
            folder = _join(root, token)
            path = _join(folder, FILE)
            _ensure_directory(cursor, root)
            _ensure_directory(cursor, folder, fresh=True)
            _preflight_cleanup(cursor, folder)
            try:
                name = connection.ops.quote_name(profile['database'])
                _execute(cursor, 'BACKUP DATABASE '+name+' TO DISK = %s WITH COPY_ONLY, CHECKSUM', [path])
                _execute(cursor, 'RESTORE VERIFYONLY FROM DISK = %s WITH CHECKSUM', [path])
            except Exception:
                # Preserve the last verified copy. Track only this owned failed
                # attempt for cleanup AFTER a later successful backup/verification.
                try:
                    _save(cursor, {**state, 'pending':[*state['pending'],token]})
                except Exception:
                    logger.warning('Не удалось записать неудачную попытку бекапа в журнал ротации.', exc_info=True)
                raise
            pending = [*state['pending'], *([state['current']] if state['current'] else [])]
            state = {**state, 'current':token, 'pending':pending}
            # Persist ownership before deleting anything: interruption can never
            # make the previous verified copy look like the new/current one.
            _save(cursor, state)
            for previous in list(pending):
                try:
                    _remove_owned(cursor, root, previous, token)
                    state['pending'].remove(previous)
                    _save(cursor, state)
                except Exception:
                    # Backup is already verified; don't block a safe migration
                    # solely on cleanup. Keep it tracked and retry next time.
                    logger.warning('Новая копия MSSQL проверена, но прежняя копия портала не удалена. Очистка будет повторена при следующем бекапе.', exc_info=True)
                    break
    return path
