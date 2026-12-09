"""Activate a freshly verified portal destination, or explicitly return to SQLite."""
import argparse
import json
import os
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from portal.application_database import PROFILE, config, load
from scripts.portal_update_state import write


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def candidate(workspace, root=ROOT, trust=False):
    workspace = Path(workspace).resolve()
    metadata = read(workspace / 'run.json')
    for name in ('verified.json', 'probe.json'):
        if read(workspace / name).get('passed') is not True:
            raise RuntimeError('Нет успешного отчёта ' + name)
    source = Path(metadata['source_sqlite']).resolve()
    from portal.local_config import database_path
    if not source.is_file() or source != database_path(root):
        raise RuntimeError('Источник переноса не совпадает с рабочей SQLite.')
    profile = dict(engine='mssql', server=metadata['server'], database=metadata['database'],
                   run_id=metadata['run_id'], trust_certificate=trust,
                   driver=os.environ.get('PORTAL_TRIAL_DRIVER','ODBC Driver 17 for SQL Server'),
                   query_timeout=3600)
    config(profile)
    return profile, source


def verify_live(profile, source):
    # Compare against the frozen live source, not a possibly older exported copy.
    os.environ.update(DJANGO_SETTINGS_MODULE='portal.settings_sqlserver_trial',
        PORTAL_TRIAL_SERVER=profile['server'], PORTAL_TRIAL_DATABASE=profile['database'],
        PORTAL_TRIAL_RUN_ID=profile['run_id'], PORTAL_TRIAL_SQLITE_SNAPSHOT=str(source),
        PORTAL_TRIAL_TRUST_CERTIFICATE='1' if profile['trust_certificate'] else '0',
        PORTAL_TRIAL_DRIVER=profile['driver'])
    import django
    django.setup()
    from portal.trial_transfer import verify_data, compatibility_probe
    report = verify_data()
    if report['passed']:
        report['probe'] = compatibility_probe()
        report['passed'] = report['probe']['passed']
    return report


def activate(workspace, *, stopped=False, trust=False, root=ROOT):
    if not stopped:
        raise RuntimeError('Сначала остановите портал и все записи в SQLite; нужен --portal-stopped.')
    root = Path(root)
    if load(root):
        raise RuntimeError('Профиль MSSQL уже включён. Повторное переключение запрещено.')
    profile, source = candidate(workspace, root, trust)
    # Prevent any SQLite writer for the complete final comparison/profile write.
    with closing(sqlite3.connect(source.as_uri()+'?mode=rw', uri=True, timeout=1)) as guard:
        guard.execute('BEGIN IMMEDIATE')
        try:
            if load(root):
                raise RuntimeError('Профиль MSSQL уже включён другим процессом.')
            report = verify_live(profile, source)
            write(Path(workspace)/'cutover-verified.json', report)
            if not report['passed']:
                raise RuntimeError('Актуальные данные не совпадают или probe не пройден. Профиль не изменён.')
            write(root/'.local'/'sqlite-cutover-reserve.json',
                  {'database_path':str(source), 'activated_at':datetime.now(timezone.utc).isoformat(),
                   'workspace':str(Path(workspace).resolve()), 'profile':profile})
            write(root/'.local'/PROFILE, profile)
        finally:
            guard.rollback()
    return profile


def rollback(*, stopped=False, accept_snapshot=False, root=ROOT):
    if not stopped or not accept_snapshot:
        raise RuntimeError('Остановите портал. Откат вернёт старый SQLite без новых записей MSSQL; нужны --portal-stopped и --accept-sqlite-snapshot.')
    root = Path(root)
    profile = load(root)
    if not profile:
        raise RuntimeError('MSSQL-профиль не включён.')
    reserve = read(root/'.local'/'sqlite-cutover-reserve.json')
    from portal.local_config import database_path
    if not Path(reserve['database_path']).is_file() or Path(reserve['database_path']).resolve() != database_path(root):
        raise RuntimeError('Путь сохранённой SQLite изменился. Автоматический откат запрещён.')
    archive = root/'.local'/('portal-database-disabled-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')+'.json')
    (root/'.local'/PROFILE).rename(archive)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=('status','activate','rollback'))
    parser.add_argument('--workspace')
    parser.add_argument('--portal-stopped', action='store_true')
    parser.add_argument('--trust-server-certificate', action='store_true')
    parser.add_argument('--accept-sqlite-snapshot', action='store_true')
    args = parser.parse_args()
    if args.action == 'status':
        profile = load(ROOT)
        print(json.dumps(profile or {'engine':'sqlite'},ensure_ascii=False,indent=2))
    elif args.action == 'activate':
        if not args.workspace:parser.error('Для переключения нужен --workspace.')
        profile = activate(args.workspace, stopped=args.portal_stopped, trust=args.trust_server_certificate)
        print('Профиль MSSQL включён: '+profile['server']+' / '+profile['database']+'. Запустите PortalComp.')
    else:
        rollback(stopped=args.portal_stopped, accept_snapshot=args.accept_sqlite_snapshot)
        print('Профиль SQLite возвращён. База MSSQL сохранена. Запустите PortalComp.')


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        from portal.sqlserver_trial_config import redact
        print(redact(error)[:1500], file=sys.stderr)
        sys.exit(1)
