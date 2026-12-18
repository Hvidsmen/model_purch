"""Read domain accounts through Windows and a targeted AD surname fallback."""
import ctypes
import hashlib
import os
import json
import re
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from django.core.cache import cache
from ctypes import wintypes
from django.conf import settings
from .windows_directory import WindowsDirectoryError, lookup_account


_catalog_lock = threading.Lock()
_jobs_lock = threading.Lock()
_jobs = {}
_workers = ThreadPoolExecutor(max_workers=2, thread_name_prefix='portal-ad')


class DirectoryPending(RuntimeError):
    pass


def _load_catalog(domain, server, exact, key, dns_domain=""):
    if key.startswith('portal-surname:v2:'):
        from .directory_surname import surname_accounts
        catalog = surname_accounts(domain, server or dns_domain, exact)
        cache.set(key, catalog, timeout=300)
        return catalog
    command = [sys.executable, '-m', 'base.windows_domains', server, exact] if domain == '__forest__' else [sys.executable, '-m', 'base.directory_search', domain, server, exact]
    if key.startswith('portal-display-users:'):
        command.extend([dns_domain, 'display'])
    elif dns_domain:
        command.append(dns_domain)
    try:
        process = subprocess.run(command, capture_output=True, timeout=15 if domain == '__forest__' else 120, check=False)
    except subprocess.TimeoutExpired:
        if domain == '__forest__':
            raise RuntimeError('Windows не определила домены AD за 15 секунд. Проверьте доступ к контроллеру домена.') from None
        raise RuntimeError('AD не ответила за 2 минуты. Проверьте доступ к контроллеру домена. Можно добавить DOMAIN\\login вручную.') from None
    if process.returncode:
        try:
            detail = json.loads(getattr(process, 'stdout', b'').decode('utf-8')).get('error', {})
            if detail.get('stage') in {'LookupAccountNameW', 'LookupAccountSidW', 'NetGetDCName', 'NetUserEnum', 'NetQueryDisplayInformation', 'DsEnumerateDomainTrustsW'} and isinstance(detail.get('code'), int):
                raise WindowsDirectoryError(detail['stage'], detail['code'])
        except (ValueError, AttributeError):
            pass
        raise RuntimeError('Не удалось получить список AD. Проверьте контроллер домена и права учётной записи службы портала. Можно указать DOMAIN\\login вручную.')
    catalog = json.loads(process.stdout.decode('utf-8'))
    cache.set(key, catalog, timeout=300)
    return catalog


def _background_catalog(domain, server, exact, key, dns_domain=""):
    with _jobs_lock:
        job = _jobs.get(key)
        if job is not None and job.done():
            del _jobs[key]
            catalog = job.result()
            cache.set(key, catalog, timeout=300)
            return catalog
        if job is None:
            for old_key, old_job in list(_jobs.items()):
                if old_job.done():
                    del _jobs[old_key]
            if len(_jobs) >= 2:
                raise DirectoryPending('Ожидаем завершения текущей загрузки AD…')
            _jobs[key] = _workers.submit(_load_catalog, domain, server, exact, key, dns_domain)
    raise DirectoryPending('Загружаем каталог AD. Первая загрузка может занять до двух минут…')


def directory_server(domain):
    """Explicit per-domain controllers override the legacy primary-domain setting."""
    configured={}
    for item in os.environ.get('PORTAL_AD_DIRECTORY_SERVERS','').split(';'):
        if not item.strip():continue
        name,separator,server=item.partition('=')
        name,server=name.strip().casefold(),server.strip()
        if not separator or not name or not server or name in configured:
            raise RuntimeError('PORTAL_AD_DIRECTORY_SERVERS: используйте DOMAIN=server;DOMAIN2=server2 без повторов доменов.')
        configured[name]=server
    return configured.get(domain.casefold(),
        os.environ.get('PORTAL_AD_DIRECTORY_SERVER','').strip() if domain.casefold()==settings.AD_NETBIOS_DOMAIN.casefold() else '')


_LATIN = str.maketrans(dict(zip(
    'абвгдежзийклмнопрстуфхцчшщъыьэюя',
    ('a', 'b', 'v', 'g', 'd', 'e', 'zh', 'z', 'i', 'y', 'k', 'l', 'm', 'n', 'o', 'p',
     'r', 's', 't', 'u', 'f', 'kh', 'ts', 'ch', 'sh', 'shch', '', 'y', '', 'e', 'yu', 'ya'),
    strict=True)))


def _normalize(text):
    return text.casefold().replace('ё', 'е')


def search_terms(query):
    for word in query.split():
        normalized = _normalize(word)
        yield normalized, normalized.translate(_LATIN)


def _matches(catalog, query, *, suggest=False):
    terms = _normalize(query).split()
    if not terms or not any(c.isalnum() for c in query):
        return []
    variants = list(search_terms(query))
    direct, latin, similar = [], [], []
    # Only offer clearly labelled suggestions for a single misspelled Russian prefix.
    prefix = terms[0] if suggest and len(terms) == 1 and re.fullmatch('[а-я]{3,}', terms[0]) else ''
    for row in catalog:
        name = _normalize(row['full_name'] or '')
        login = _normalize(row['username'].rsplit('\\', 1)[-1])
        fields = name + ' ' + login
        if all(word in fields for word in terms):
            direct.append(row)
            if len(direct) == 50:
                break
        elif len(latin) < 50 and all(word in fields or (alt and alt in fields) for word, alt in variants):
            latin.append({**row, 'match': 'latin'})
        elif prefix and len(similar) < 10 and any(
                word.startswith(prefix[0]) and len(word) >= len(prefix)
                and sum(a != b for a, b in zip(prefix, word)) == 1 for word in name.split()):
            similar.append({**row, 'match': 'similar'})
    return (direct + latin)[:50] or similar


def search_accounts(query, *, background=False, domain=None):
    if os.name != 'nt':
        raise RuntimeError('Поиск AD доступен на Windows-сервере, включённом в домен.')
    from .windows_domains import domain_map
    requested = domain or settings.AD_NETBIOS_DOMAIN
    exact = query.strip()
    if '\\' in exact:
        requested, exact = exact.split('\\', 1)
    elif '@' in exact:
        exact, suffix = exact.rsplit('@', 1)
        domains = domain_map(background=background)
        requested = next((name for name, dns in domains.items() if dns == suffix.casefold()), '')
    term = exact.strip()
    if not term:
        return []
    dns_domain = ""
    if requested.casefold() != settings.AD_NETBIOS_DOMAIN.casefold():
        domains = domain_map(background=background)
        if requested.casefold() not in domains:
            raise RuntimeError('Домен не найден среди доменов AD и доверенных доменов Windows. Выберите домен из списка.')
        dns_domain = domains[requested.casefold()] or ""
    domain = requested
    server = directory_server(domain)
    if not domain:
        raise RuntimeError('Задайте PORTAL_AD_NETBIOS_DOMAIN для поиска AD.')
    key = 'portal-domain-users:' + domain.casefold() + ':' + server.casefold()
    if re.fullmatch(r'[a-zA-Z0-9_.-]+', term):
        login_key = key + ':login:' + term.casefold()
        accounts = _catalog(domain, server, term, login_key, '', background)
        hits = [row for row in accounts if row['username'].casefold() == (domain + '\\' + term).casefold()][:1]
        # Only the interactive, unqualified search may fall back to a partial login.
        if hits or not background or '\\' in query or '@' in query or not re.fullmatch('[a-zA-Z]{3,}', term):
            return hits
    catalog = _catalog(domain, server, '', key, '' if server else dns_domain, background)
    interactive = background and '\\' not in query and '@' not in query
    hits = _matches(catalog, term, suggest=interactive)
    if interactive and (not hits or hits[0].get('match') == 'similar'):
        # The Windows display list can include names missing from NetUserEnum.
        display_key = 'portal-display-users:' + domain.casefold() + ':' + server.casefold()
        display = _catalog(domain, server, '', display_key, '' if server else dns_domain, background)
        if display:
            matches = _matches(display, term)
            if matches:
                return matches
        if re.fullmatch('[а-яё]{3,}(?:-[а-яё]+)*', term.casefold()):
            digest = hashlib.sha256(term.casefold().encode()).hexdigest()
            surname_key = 'portal-surname:v2:' + domain.casefold() + ':' + server.casefold() + ':' + digest
            rows = _catalog(domain, server, term, surname_key, dns_domain, background)
            if rows:
                return rows
    if not catalog:
        raise RuntimeError('Windows не вернула активных сотрудников. Проверьте домен и права службы портала на чтение каталога.')
    return hits


def _catalog(domain, server, exact, key, dns_domain, background):
    catalog = cache.get(key)
    if catalog is None and background:
        catalog = _background_catalog(domain, server, exact, key, dns_domain)
    if catalog is None:
        if not _catalog_lock.acquire(timeout=0.2):
            raise DirectoryPending('Список AD уже загружается. Повторите поиск через несколько секунд.')
        try:
            catalog = cache.get(key)
            if catalog is None:
                catalog = _load_catalog(domain, server, exact, key, dns_domain)
        finally:
            _catalog_lock.release()
    return catalog


def _rediscover_controller(api, domain, dns_domain):
    # The first member of DOMAIN_CONTROLLER_INFOW is the UNC controller name.
    class ControllerInfo(ctypes.Structure):
        _fields_ = [('name', wintypes.LPWSTR)]

    info = ctypes.POINTER(ControllerInfo)()
    api.DsGetDcNameW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p,
                                wintypes.LPCWSTR, wintypes.ULONG, ctypes.POINTER(type(info))]
    api.DsGetDcNameW.restype = wintypes.DWORD
    # DS_FORCE_REDISCOVERY | DS_DIRECTORY_SERVICE_REQUIRED | DS_RETURN_DNS_NAME
    flags = 0x00000001 | 0x00000010 | 0x40000000
    flags |= 0x00020000 if dns_domain else 0x00010000  # DNS or flat domain name
    status = api.DsGetDcNameW(None, dns_domain or domain, None, None, flags, ctypes.byref(info))
    if status:
        return None
    try:
        return info.contents.name if info else None
    finally:
        if info:
            api.NetApiBufferFree(info)


def _read_windows_accounts(domain, configured_server='', exact='', dns_domain='', source=''):
    if exact:
        return lookup_account(domain, exact)
    api = ctypes.WinDLL('Netapi32.dll')
    api.NetApiBufferFree.argtypes = [ctypes.c_void_p]
    reader = _display_users if source == 'display' else _enumerate_users
    if configured_server:
        return reader(api, domain, '\\\\' + configured_server.lstrip('\\'))
    buffer = ctypes.c_void_p()
    api.NetGetDCName.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
    api.NetGetDCName.restype = wintypes.DWORD
    server = None
    try:
        status = api.NetGetDCName(None, domain, ctypes.byref(buffer))
        if status:
            raise WindowsDirectoryError('NetGetDCName', status)
        try:
            server = ctypes.wstring_at(buffer)
        finally:
            api.NetApiBufferFree(buffer)
        return reader(api, domain, server)
    except WindowsDirectoryError as error:
        if error.code not in (53, 1311, 1355, 1722):
            raise
        alternate = _rediscover_controller(api, domain, dns_domain)
        if not alternate or alternate.casefold() == (server or '').casefold():
            raise
        return reader(api, domain, alternate)


def _display_users(api, domain, server):
    class DisplayUser(ctypes.Structure):
        _fields_ = [('name', wintypes.LPWSTR), ('comment', wintypes.LPWSTR),
                    ('flags', wintypes.DWORD), ('full_name', wintypes.LPWSTR),
                    ('user_id', wintypes.DWORD), ('next_index', wintypes.DWORD)]

    query = api.NetQueryDisplayInformation
    query.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                      wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(ctypes.c_void_p)]
    query.restype = wintypes.DWORD
    index = scanned = 0
    results = []
    while True:
        read, buffer = wintypes.DWORD(), ctypes.c_void_p()
        status = query(server, 1, index, 1000, 262144, ctypes.byref(read), ctypes.byref(buffer))
        try:
            if status not in (0, 234):  # ERROR_MORE_DATA
                raise WindowsDirectoryError('NetQueryDisplayInformation', status)
            rows = ctypes.cast(buffer, ctypes.POINTER(DisplayUser))
            for i in range(read.value):
                user = rows[i]
                # UF_NORMAL_ACCOUNT, excluding UF_ACCOUNTDISABLE.
                if user.name and user.flags & 0x200 and not user.flags & 2:
                    results.append({'username': (domain + '\\' + user.name).casefold(),
                                    'full_name': user.full_name or ''})
            if status == 0:
                return results
            scanned += read.value
            if not read.value or scanned >= 50000 or rows[read.value - 1].next_index == index:
                raise RuntimeError('Не удалось дочитать список пользователей Windows.')
            index = rows[read.value - 1].next_index
        finally:
            if buffer:
                api.NetApiBufferFree(buffer)


def _enumerate_users(api, domain, server):
    class UserInfo(ctypes.Structure):
        _fields_ = [('name', wintypes.LPWSTR), ('full_name', wintypes.LPWSTR), ('comment', wintypes.LPWSTR), ('flags', wintypes.DWORD), ('user_id', wintypes.DWORD)]
    api.NetUserEnum.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(ctypes.c_size_t)]
    api.NetUserEnum.restype = wintypes.DWORD
    resume = ctypes.c_size_t(0)
    results = []
    scanned = 0
    while True:
        read, total = wintypes.DWORD(), wintypes.DWORD()
        buffer = ctypes.c_void_p()
        status = api.NetUserEnum(server, 20, 2, ctypes.byref(buffer), 262144, ctypes.byref(read), ctypes.byref(total), ctypes.byref(resume))
        try:
            if status not in (0, 234):
                raise WindowsDirectoryError('NetUserEnum', status)
            rows = ctypes.cast(buffer, ctypes.POINTER(UserInfo))
            for index in range(read.value):
                row = rows[index]
                username = (domain + '\\' + row.name).casefold()
                full_name = row.full_name or ''
                if not row.flags & 2:
                    results.append({'username': username, 'full_name': full_name})
            scanned += read.value
        finally:
            if buffer:
                api.NetApiBufferFree(buffer)
        if status == 0:
            return results
        if not read.value or scanned >= 50000:
            raise RuntimeError('Слишком большой каталог AD. Уточните настройки поиска у администратора домена.')


if __name__ == '__main__':
    try:
        accounts = _read_windows_accounts(*sys.argv[1:])
        sys.stdout.buffer.write(json.dumps(accounts, ensure_ascii=False).encode('utf-8'))
    except WindowsDirectoryError as error:
        sys.stdout.buffer.write(json.dumps({'error': {'stage': error.stage, 'code': error.code}}).encode('utf-8'))
        sys.exit(1)
    except Exception:
        sys.exit(1)
