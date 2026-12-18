"""Targeted AD lookup under the service identity when Windows lists miss a surname."""
import json
import os
from pathlib import Path
import re
import subprocess


# Pass ASCII JSON on stdin so the Windows console code page cannot alter Cyrillic.
_LOOKUP = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$request = ConvertFrom-Json -InputObject ([Console]::ReadLine())
$domain = $request.domain
$hostName = $request.server
Add-Type -AssemblyName System.DirectoryServices
$auth = [System.DirectoryServices.AuthenticationTypes]'Secure, Signing, Sealing'
try {
    $root = [System.DirectoryServices.DirectoryEntry]::new("LDAP://$hostName/RootDSE", $null, $null, $auth)
    $dn = [string]$root.Properties['defaultNamingContext'].Value
    if (!$dn) { throw 'No domain context' }
    $base = [System.DirectoryServices.DirectoryEntry]::new("LDAP://$hostName/$dn", $null, $null, $auth)
    $search = [System.DirectoryServices.DirectorySearcher]::new($base)
    $search.ReferralChasing = [System.DirectoryServices.ReferralChasingOption]::None
    $search.Filter = $request.filter
    $search.SizeLimit = 50
    $search.ServerTimeLimit = [TimeSpan]::FromSeconds(8)
    foreach ($field in 'samaccountname','displayname','sn','givenname','cn','objectsid','useraccountcontrol') {
        [void]$search.PropertiesToLoad.Add($field)
    }
    $results = $search.FindAll()
    $rows = @()
    foreach ($item in $results) {
        $p = $item.Properties
        if (!$p['useraccountcontrol'].Count -or ([int]$p['useraccountcontrol'][0] -band 2)) { continue }
        $login = [string]$p['samaccountname'][0]
        if (!$login) { continue }
        $sid = [System.Security.Principal.SecurityIdentifier]::new([byte[]]$p['objectsid'][0], 0)
        $name = $sid.Translate([System.Security.Principal.NTAccount]).Value
        if ($name -ine "$domain\$login") { continue }
        $full = [string]$p['displayname'][0]
        if (!$full) { $full = ([string]$p['sn'][0] + ' ' + [string]$p['givenname'][0]).Trim() }
        if (!$full) { $full = [string]$p['cn'][0] }
        $rows += @{ username = $name; full_name = $full }
    }
    [Console]::Write((ConvertTo-Json -InputObject $rows -Compress))
} finally {
    if ($results) { $results.Dispose() }
    if ($search) { $search.Dispose() }
    if ($base) { $base.Dispose() }
    if ($root) { $root.Dispose() }
}
"""


def _name_filter(prefix):
    from .directory_search import search_terms
    # Allow letters and internal hyphens only. No user-supplied LDAP operators.
    if not re.fullmatch(r'[а-яё]{3,}(?:-[а-яё]+)*', prefix.casefold()):
        return ''
    normalized, latin = next(search_terms(prefix))
    names = ''.join(f'({field}=*{word}*)' for word in dict.fromkeys((prefix.casefold(), normalized))
                    for field in ('sn', 'displayName', 'cn'))
    login = f'(sAMAccountName=*{latin}*)' if len(latin) >= 3 else ''
    return f'(&(objectCategory=person)(objectClass=user)(|{names}{login}))'


def surname_accounts(domain, server, prefix):
    query = _name_filter(prefix)
    if not query or not re.fullmatch(r'[\w.-]+', domain):
        return []
    executable = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    payload = dict(domain=domain, server=server.lstrip('\\') or domain, filter=query)
    try:
        result = subprocess.run([str(executable), '-NoProfile', '-NonInteractive', '-Command', _LOOKUP],
                                input=(json.dumps(payload) + '\n').encode('ascii'), capture_output=True,
                                timeout=12, check=True)
        rows = json.loads(result.stdout.decode('utf-8-sig'))
        return [{'username': row['username'].casefold(), 'full_name': row['full_name'] or ''}
                for row in rows[:50] if row['username'].casefold().startswith(domain.casefold() + '\\')]
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, AttributeError):
        raise RuntimeError('Не удалось проверить ФИО и логин в AD. Укажите точный логин DOMAIN\\login.') from None
