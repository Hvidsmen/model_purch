"""Look up one user's mail attribute under the Windows service identity."""
import os
from pathlib import Path
import re
import subprocess

from django.core.exceptions import ValidationError
from django.core.validators import validate_email

from .windows_domains import domain_map


# UserPrincipal.EmailAddress maps to AD 'mail'. Values travel on stdin, never as code.
_LOOKUP = r"""
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$domain = [Console]::ReadLine()
$login = [Console]::ReadLine()
Add-Type -AssemblyName System.DirectoryServices.AccountManagement
$ctx = [System.DirectoryServices.AccountManagement.PrincipalContext]::new(
    [System.DirectoryServices.AccountManagement.ContextType]::Domain, $domain)
try {
    $user = [System.DirectoryServices.AccountManagement.UserPrincipal]::FindByIdentity(
        $ctx, [System.DirectoryServices.AccountManagement.IdentityType]::SamAccountName, $login)
    if (!$user) { exit 2 }
    try {
        $name = $user.Sid.Translate([System.Security.Principal.NTAccount]).Value
        if ($name -ine "$domain\$login" -or $user.Enabled -ne $true) { exit 2 }
        [Console]::Write([string]$user.EmailAddress)
    } finally { $user.Dispose() }
} finally { $ctx.Dispose() }
"""


def account_email(username):
    domain, _, login = username.partition('\\')
    if not re.fullmatch(r'[A-Za-z0-9_.-]+', domain) or not re.fullmatch(r'[\w.-]+', login):
        raise ValueError('Укажите доменный логин в формате DOMAIN\\login.')
    if domain.casefold() not in domain_map():
        raise ValueError('Домен не найден в списке доменов Windows.')
    executable = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    try:
        result = subprocess.run([str(executable), '-NoProfile', '-NonInteractive', '-Command', _LOOKUP],
                                input=f'{domain}\n{login}\n'.encode(), capture_output=True, timeout=12)
        email = result.stdout.decode('utf-8-sig').strip()
    except (OSError, UnicodeError, subprocess.TimeoutExpired):
        raise RuntimeError('Не удалось получить почту из AD. Проверьте доступ службы портала к домену.') from None
    if result.returncode == 2:
        raise ValueError('Активная учётная запись с этим доменным логином не найдена.')
    if result.returncode:
        raise RuntimeError('Не удалось прочитать почту. Проверьте доступ службы портала к AD.')
    if not email:
        raise ValueError('AD не вернул адрес в поле mail. Укажите почту вручную.')
    try:
        validate_email(email)
    except ValidationError:
        raise ValueError('В AD указан некорректный адрес. Проверьте почту вручную.') from None
    return email
