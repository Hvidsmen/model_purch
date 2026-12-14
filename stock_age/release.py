"""Only the private web assets are installed. Never import code from Git."""
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from django.conf import settings

from scripts.split_monitoring_runtime import lock

REPOSITORY = "https://github.com/bse-sb/Split-monitoring.git"
BRANCH = "handoff/stock-age-2026-11-30"
FOLDER = "reports/stock-age/stock_age"
FILES = ("Шаблон.html", "loader.js", "Дашборд.js")


class InvalidRelease(Exception):
    pass


def directory(config_path=None):
    return Path(config_path or settings.SPLIT_MONITORING_CONFIG).resolve().parent / "stock-age"


def current():
    try:
        version = (directory() / "current").read_text("ascii").strip()
    except (OSError, UnicodeError):
        return ""
    return version if re.fullmatch("[0-9a-f]{40}", version) else ""


def assemble(parts):
    template, loader, dashboard = parts
    if (template.count("__SCRIPT__") != 1 or template.count("__DATA__") != 1
            or template.count("<body>") != 1 or loader.count("__DASHBOARD__") != 1
            or "?data=1" not in loader or "suppliedSnapshot" not in dashboard
            or any("</script" in js.lower() for js in (loader, dashboard))):
        raise InvalidRelease()
    script = loader.replace("__DASHBOARD__", dashboard)
    return template.replace("__DATA__", "").replace("__SCRIPT__", script)


def fetch(folder):
    def git(*args):
        return subprocess.run(
            ["git", "-c", "credential.interactive=false", *args], cwd=folder,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "Never"},
            check=True, timeout=30, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        ).stdout

    git("init", "--bare", "--quiet")
    git("fetch", "--depth=1", "--no-tags", "--no-recurse-submodules",
        REPOSITORY, "refs/heads/" + BRANCH)
    commit = git("rev-parse", "--verify", "FETCH_HEAD^{commit}").decode("ascii").strip()
    if not re.fullmatch("[0-9a-f]{40}", commit):
        raise InvalidRelease()
    parts = []
    for name in FILES:
        ref = f"{commit}:{FOLDER}/{name}"
        if not 0 < int(git("cat-file", "-s", ref)) <= 4 * 1024 * 1024:
            raise InvalidRelease()
        parts.append(git("cat-file", "blob", ref).decode("utf-8-sig"))
    return commit, assemble(parts)


def install(config_path=None):
    root = directory(config_path)
    with lock(root / "install.lock"):
        with TemporaryDirectory(dir=root) as tmp:
            stage = Path(tmp)
            version, page = fetch(stage)
            (stage / "report.html").write_text(page, encoding="utf-8")
            (stage / "revision").write_text(version, encoding="ascii")
            (stage / "report.html").replace(root / (version + ".html"))
            (stage / "revision").replace(root / "current")
    return version
