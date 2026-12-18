"""Targeted AD lookup under the service identity when Windows lists miss a surname."""
import json
import os
from pathlib import Path
import re
import subprocess


# The domain and surname are data on stdin. Only the trailing wildcard is intentional.
_LOOKUP = r"""
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$domain = [Console]::ReadLine()
$server = [Console]::ReadLine()
$prefix = [Console]::ReadLine()
Add-Type -AssemblyName System.DirectoryServices.AccountManagement
$ctx = [System.DirectoryServices.AccountManagement.PrincipalContext]::new(
    [System.DirectoryServices.AccountManagement.ContextType]::Domain, $server)
try {
    $user = [System.DirectoryServices.AccountManagement.UserPrincipal]::new($ctx)
    $user.Surname = $prefix + '*'
    $user.Enabled = $true
    $search = [System.DirectoryServices.AccountManagement.PrincipalSearcher]::new($user)
    $search.GetUnderlyingSearcher().SizeLimit = 50
    $results = $search.FindAll()
    $rows = @()
    foreach ($item in $results) {
        try {
            if ($item.Enabled -ne $true -or !$item.SamAccountName) { continue }
            $name = $item.Sid.Translate([System.Security.Principal.NTAccount]).Value
            if ($name -ine "$domain\$($item.SamAccountName)") { continue }
            $full = $item.DisplayName
            if (!$full) { $full = "$($item.Surname) $($item.GivenName)".Trim() }
            $rows += @{ username = $name; full_name = $full }
        } finally { $item.Dispose() }
    }
    [Console]::Write((ConvertTo-Json -InputObject $rows -Compress))
} finally {
    if ($results) { $results.Dispose() }
    if ($search) { $search.Dispose() }
    if ($user) { $user.Dispose() }
    $ctx.Dispose()
}
"""


def surname_accounts(domain, server, prefix):
    if not re.fullmatch(r'[а-яёА-ЯЁ-]{3,100}', prefix) or not re.fullmatch(r'[\w.-]+', domain):
        return []
    executable = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    host = server.lstrip('\\') or domain
    try:
        result = subprocess.run([str(executable), '-NoProfile', '-NonInteractive', '-Command', _LOOKUP],
                                input=f'{domain}\n{host}\n{prefix}\n'.encode(), capture_output=True,
                                timeout=12, check=True)
        rows = json.loads(result.stdout.decode('utf-8-sig'))
        return [{'username': row['username'].casefold(), 'full_name': row['full_name'] or ''}
                for row in rows[:50] if row['username'].casefold().startswith(domain.casefold() + '\\')]
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, AttributeError):
        raise RuntimeError('Не удалось проверить фамилию в AD. Укажите точный логин DOMAIN\\login.') from None
