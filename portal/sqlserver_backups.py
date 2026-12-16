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
PREVIOUS_DIRECTORY = r'G:\SQLBackups\Portal'
BACKUP_PARENT = r'T:\SQLBackups'
BACKUP_DIRECTORY = BACKUP_PARENT + r'\Portal'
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


def _validate_registry(value, root):
    if (not isinstance(value, dict) or set(value) != {'format','root','current','pending'}
            or type(value['format']) is not int or value['format'] != 1
            or not root or value['root'] != root or not isinstance(value['pending'], list)
            or len(value['pending']) > 32):
        raise ValueError()
    tokens = value['pending'] + ([value['current']] if value['current'] is not None else [])
    if any(not isinstance(t, str) or not TOKEN.fullmatch(t) for t in tokens) or len(tokens) != len(set(tokens)):
        raise ValueError()


def _state(cursor, root, legacy_root=None):
    rows = _query(cursor, "SELECT CAST(value AS nvarchar(3750)) FROM sys.extended_properties WHERE class=0 AND name=%s", [STATE])
    empty = {'format':1, 'root':root, 'current':None, 'pending':[]}
    if not rows:
        return empty
    try:
        value = json.loads(rows[0][0])
        # The only permitted chain is T: -> previous G: -> instance default.
        # Either earlier transition can still have registered cleanup pending.
        previous = _join(PREVIOUS_DIRECTORY, root.rsplit('\\', 1)[-1])
        allowed = [root, previous]
        if legacy_root and legacy_root.casefold() not in {r.casefold() for r in allowed}:
            allowed.append(legacy_root)
        entry = value
        while True:
            if not isinstance(entry, dict):
                raise ValueError()
            index = allowed.index(entry.get('root'))
            _validate_registry({k:v for k,v in entry.items() if k != 'legacy'}, allowed[index])
            allowed = allowed[index+1:]
            if 'legacy' not in entry:
                break
            entry = entry['legacy']
        return value if value['root'] == root else {**empty, 'legacy':value}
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


def _backup_options(cursor):
    # Both capacity and database size must come from the SQL Server host.
    drive = BACKUP_PARENT[0]
    drives = _query(cursor, 'EXEC master.sys.xp_fixeddrives')
    free_mb = next((int(mb) for letter, mb in drives if str(letter).upper() == drive), None)
    if free_mb is None:
        raise RuntimeError(f'Диск {drive}: недоступен службе SQL Server для резервной копии.')
    pages, edition = _query(cursor, """
        SELECT SUM(CONVERT(bigint, COALESCE(FILEPROPERTY(name, 'SpaceUsed'), size))),
               CONVERT(nvarchar(128), SERVERPROPERTY('Edition'))
        FROM sys.database_files WHERE type = 0
    """)[0]
    if not pages or pages < 0:
        raise RuntimeError('Не удалось оценить объём резервной копии SQL Server.')
    # Budget uncompressed allocated pages plus room for log and concurrent growth.
    required_mb = (int(pages) * 115 + 12799) // 12800 + 1024
    if free_mb < required_mb:
        raise RuntimeError(f'Недостаточно места для резервной копии MSSQL на {drive}: '
                           f'свободно {free_mb} МБ, требуется примерно {required_mb} МБ.')
    if str(edition).lower().startswith(('enterprise', 'standard', 'developer', 'evaluation')):
        return ', COMPRESSION'
    return ''


def backup(connection, profile):
    if not connection.get_autocommit():
        raise RuntimeError('BACKUP DATABASE нельзя выполнять внутри транзакции.')
    assert_identity(connection, profile)
    with connection.cursor() as cursor:
        with _lock(cursor, profile['database']):
            rows = _query(cursor, "SELECT CAST(SERVERPROPERTY('InstanceDefaultBackupPath') AS nvarchar(4000))")
            directory = rows[0][0] if rows else None
            suffix = 'PortalMigrationBackups-' + profile['database']
            root = _join(BACKUP_DIRECTORY, suffix)
            # The instance default is only used to validate prior ownership.
            legacy_root = _join(directory, suffix) if directory else None
            if legacy_root and legacy_root.casefold() == root.casefold():
                legacy_root = None
            state = _state(cursor, root, legacy_root)
            if len(state['pending']) >= 32:
                raise RuntimeError('Не удалены предыдущие бекапы портала. Требуется исправить права очистки.')
            options = _backup_options(cursor)
            token = uuid4().hex
            folder = _join(root, token)
            path = _join(folder, FILE)
            _ensure_directory(cursor, BACKUP_PARENT)
            _ensure_directory(cursor, BACKUP_DIRECTORY)
            _ensure_directory(cursor, root)
            _ensure_directory(cursor, folder, fresh=True)
            _preflight_cleanup(cursor, folder)
            try:
                name = connection.ops.quote_name(profile['database'])
                _execute(cursor, 'BACKUP DATABASE '+name+' TO DISK = %s WITH COPY_ONLY, CHECKSUM'+options, [path])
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
            # Retire registered copies only after the new copy is durable.
            while 'legacy' in state:
                legacy = state['legacy']
                try:
                    for previous in list(legacy['pending']):
                        _remove_owned(cursor, legacy['root'], previous, token)
                        legacy['pending'].remove(previous)
                        _save(cursor, state)
                    if legacy['current']:
                        _remove_owned(cursor, legacy['root'], legacy['current'], token)
                    if 'legacy' in legacy:
                        state['legacy'] = legacy['legacy']
                    else:
                        del state['legacy']
                    _save(cursor, state)
                except Exception:
                    logger.warning('Копия на T: проверена. Очистка прежнего каталога будет повторена.', exc_info=True)
                    break
    return path
