"""Install a pinned private dependency without putting its contents in this repository."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

REVISION = 'c022d21972557a3de8e05c4c39b19c6f467157f0'
PREVIOUS = '69ba99cfeccc92697b000213f8ead0ffe1614374'
SOURCE = 'https://github.com/bse-sb/Planning.git'


def checkout(root):
    return Path(root) / '.local' / 'planning-sb' / REVISION


def install(root):
    target = checkout(root)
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
        git('fetch', '--depth=1', '--no-tags', SOURCE, REVISION)
        git('checkout', '--detach', REVISION)
        if git('rev-parse', 'HEAD') != REVISION.encode():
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


def installed(root):
    folder = checkout(root)
    return folder if folder.is_dir() else folder.parent / PREVIOUS


def applications(root):
    folder = installed(root)
    if not folder.is_dir():
        return []
    # Prefer the release over the legacy module of the same name.
    sys.path[:0] = [str(folder), str(folder / 'projects' / 'stock-age')]
    from planning_portal import portal_apps
    return portal_apps()


if __name__ == '__main__':
    install(Path(__file__).resolve().parents[1])
    print('Planning', REVISION)
