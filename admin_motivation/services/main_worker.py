"""Recover a main run only on positive evidence its local worker exited."""
import os
from pathlib import Path
import socket
import subprocess

from django.conf import settings
from django.utils import timezone

from ..models import ShareholderCalculation


def identity(pid):
    return {'worker_pid': pid, 'worker_host': socket.gethostname()}


def stale(run):
    if not run or run.main_job_id != 1 or run.state not in ('running', 'queued'):
        return False
    last = run.metadata.get('progress_at')
    if not isinstance(last, int):
        last = (run.started_at or run.created_at).timestamp()
    return timezone.now().timestamp() - last >= 300


def _alive(pid):
    if os.name == 'nt':
        # os.kill(pid, 0) terminates a process on Windows.
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        if not handle:
            return False if ctypes.get_last_error() == 87 else None
        try:
            return {0: False, 258: True}.get(kernel.WaitForSingleObject(handle, 0))
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except (OSError, OverflowError):
        return None
    return True


def _legacy_alive(run):
    # Old Windows workers inherited a writable stdout/stderr handle to this
    # run's log. Require both a local log with no writer and a complete CIM check.
    if os.name != 'nt' or run.state != 'running':
        return None
    path = Path(settings.BASE_DIR) / '.local' / 'shareholder-runs' / f'{run.pk}.log'
    script = r"""
$ErrorActionPreference = 'Stop'
$id = [Console]::ReadLine()
$log = [IO.File]::Open($env:MAIN_RUN_LOG,'Open','Read','Read')
try {
    $workers = @(Get-CimInstance Win32_Process -Filter "Name LIKE 'python%.exe'")
    if (!$workers.Count) { exit 2 }
    foreach ($worker in $workers) {
        if (!$worker.CommandLine) { exit 2 }
        if ($worker.CommandLine -like "*$id*") { exit 1 }
    }
    [Console]::Write('absent')
} finally { $log.Dispose() }
"""
    try:
        shell = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
        result = subprocess.run([str(shell), '-NoProfile', '-NonInteractive', '-Command', script],
                                input=(str(run.pk) + '\n').encode(), env={**os.environ, 'MAIN_RUN_LOG': str(path)},
                                timeout=12, capture_output=True)
    except (KeyError, OSError, subprocess.TimeoutExpired):
        return None
    return False if result.returncode == 0 and result.stdout == b'absent' else None


def worker_alive(run, *, legacy=False):
    pid = run.metadata.get('worker_pid')
    host = run.metadata.get('worker_host')
    if not host and not pid and legacy:
        return _legacy_alive(run)
    if host != socket.gethostname() or type(pid) is not int or not 0 < pid < 2**32:
        return None
    return _alive(pid)


def recover(run, *, legacy=False):
    if not stale(run) or worker_alive(run, legacy=legacy) is not False:
        return False
    # A worker may have claimed a queued run or published while we checked.
    return bool(ShareholderCalculation.objects.filter(
        pk=run.pk, main_job_id=1, state=run.state, stage=run.stage, started_at=run.started_at,
        metadata=run.metadata,
    ).update(state='failed', completed_at=timezone.now(), stage=('Расчёт прерван · ' + run.stage)[:200],
             error='Процесс расчёта завершился без итогового статуса. Можно запустить расчёт заново.'))
