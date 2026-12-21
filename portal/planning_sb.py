"""Install a pinned private dependency without putting its contents in this repository."""
import os
import re
from pathlib import Path
import subprocess
import sys
import tempfile

REVISION = 'd7544b1f6443be53c78a6ea1661cdcb203e22a3e'
FALLBACKS = (
    'e765c9e0ee0f96cc920a9ed0d93eb6c48c5289d8',
    'c022d21972557a3de8e05c4c39b19c6f467157f0',
)
PREVIOUS = '69ba99cfeccc92697b000213f8ead0ffe1614374'
SOURCE = 'https://github.com/bse-sb/Planning.git'


def checkout(root, revision=REVISION):
    if not re.fullmatch('[0-9a-f]{40}', revision):
        raise ValueError('Некорректная версия Planning.')
    return Path(root) / '.local' / 'planning-sb' / revision


def install(root, revision=REVISION):
    target = checkout(root, revision)
    if target.is_dir():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, GIT_TERMINAL_PROMPT='0', GCM_INTERACTIVE='Never')
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        folder = Path(tmp) / 'source'

        def git(*args):
            return subprocess.run(['git', *args], cwd=folder, env=env, check=True,
                                  timeout=120, capture_output=True).stdout.strip()

        folder.mkdir()
        git('init', '--quiet')
        git('fetch', '--depth=1', '--no-tags', SOURCE, revision)
        git('checkout', '--detach', revision)
        if git('rev-parse', 'HEAD') != revision.encode():
            raise RuntimeError('Не удалось проверить версию Planning.')
        subprocess.run([sys.executable, '-c', 'from planning_portal import portal_apps; portal_apps()'],
                       check=True, cwd=folder, timeout=30)
        folder.rename(target)


def prepare(root):
    try:
        install(root)
    except (OSError, subprocess.SubprocessError, RuntimeError) as error:
        print(f'Портал SB: Planning не установлен ({type(error).__name__}). '
              'Проверьте доступ Git к bse-sb/Planning и повторите python -m portal.planning_sb. '
              'Сохранён прежний раздел.', flush=True)


def latest():
    result = subprocess.run(['git', 'ls-remote', '--exit-code', SOURCE, 'refs/heads/main'],
                            env=dict(os.environ, GIT_TERMINAL_PROMPT='0', GCM_INTERACTIVE='Never'),
                            check=True, capture_output=True, timeout=90, text=True)
    return result.stdout.split()[0]


def marker(root):
    return checkout(root).parent / 'active.json'


def installed(root):
    from scripts.portal_update_state import read
    selected = read(marker(root), {}).get('revision')
    if selected:
        return checkout(root, selected)
    for revision in (REVISION, *FALLBACKS):
        folder = checkout(root, revision)
        if folder.is_dir():
            return folder
    return checkout(root, PREVIOUS)


def stage(root, target):
    current = installed(root)
    install(root, target)
    candidate = checkout(root, target)

    def migrations(folder):
        # A fresh Django app ships an empty package even when it has no migrations.
        files = {p.relative_to(folder): p.read_bytes() for p in folder.rglob('migrations/*.py')}
        packages = {p.parent for p in files if p.name != '__init__.py'}
        return {p: data for p, data in files.items() if p.parent in packages or data}

    if not current.is_dir() or migrations(current) != migrations(candidate):
        raise RuntimeError('Изменились миграции Planning. Требуется обновление через администратора DA.')
    try:
        subprocess.run([sys.executable, 'manage.py', 'check', '--settings=portal.settings_local'],
                       cwd=root, env=dict(os.environ, PORTAL_SB_CANDIDATE=target),
                       check=True, timeout=120)
    except subprocess.CalledProcessError as error:
        raise RuntimeError('Новый выпуск Planning не прошёл проверку Django. '
                           'Проверьте регистрацию разделов и маршруты в журнале задания.') from error


def applications(root, folder=None):
    folder = folder or installed(root)
    if not folder.is_dir():
        return []
    # Prefer the release over the legacy module of the same name.
    sys.path[:0] = [str(folder), str(folder / 'projects' / 'stock-age')]
    from planning_portal import portal_apps
    return portal_apps()


if __name__ == '__main__':
    install(Path(__file__).resolve().parents[1])
    print('Planning', REVISION)
