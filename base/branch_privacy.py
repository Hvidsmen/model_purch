"""Temporary, portal-wide presentation masking for the motivation demonstration."""
from functools import lru_cache
import html
import io
import json
import logging
from os.path import commonprefix
import re
from urllib.parse import quote, quote_plus
from zipfile import ZipFile, ZIP_DEFLATED

from django.conf import settings
from django.http import HttpResponse
from django.utils.cache import add_never_cache_headers

from .branch_aliases import BRANCH, LABEL, collect, code, observed, is_person_author

log = logging.getLogger(__name__)


def escaped(value):
    return (value, html.escape(value), quote(value, safe=''), quote_plus(value),
            json.dumps(value)[1:-1], json.dumps(value, ensure_ascii=False)[1:-1],
            value.encode('ascii', 'xmlcharrefreplace').decode())


def prefix_pattern(keys, depth=0):
    """Factor shared prefixes while trying the longest matching spelling first."""
    if depth >= 48:
        return '(?:' + '|'.join(map(re.escape, keys)) + ')'
    if len(keys) == 1:
        return re.escape(keys[0])
    prefix = commonprefix(keys)
    if prefix:
        suffixes = [key[len(prefix):] for key in keys]
        return re.escape(prefix) + prefix_pattern(suffixes, depth + 1)
    branches = {}
    optional = False
    for key in keys:
        if key:
            branches.setdefault(key[0], []).append(key[1:])
        else:
            optional = True
    parts = [re.escape(first) + prefix_pattern(tails, depth + 1) for first, tails in branches.items()]
    if len(parts) == 1 and not optional:
        return parts[0]
    return '(?:' + '|'.join(parts) + ')' + ('?' if optional else '')


@lru_cache(maxsize=4)
def compiled_aliases(entries):
    # The complete mapping, including session-only authors, is the cache key.
    # Only the immutable matcher is reused, never a user's response or filters.
    return Aliases(dict(entries))


class Aliases:
    def __init__(self, names):
        self.originals = {}
        self.fields = {}
        self.values = {}
        self.numbers = {}
        for original, alias in names.items():
            if not original.strip():
                continue
            # Variants of one name share a label. Give editable fields a
            # unique value so saving them unchanged preserves the original.
            field = alias
            if alias in self.originals and self.originals[alias] != original:
                field = alias + '-' + code(original)
            self.originals[field] = original
            self.fields[original] = field
            if original.isdecimal():
                self.numbers[original] = alias
                continue
            if alias.startswith('Имя ') and ' ' not in original:
                continue
            for key, value in zip(escaped(original), escaped(alias)):
                self.values.setdefault(key.casefold(), value)
        self.originals[LABEL] = BRANCH
        keys = sorted(self.values, key=lambda key: (-len(key), key))
        self.pattern = re.compile(r'(?<!\w)' + prefix_pattern(keys) + r'(?!\w)', re.I)

    def mask(self, text):
        return self.pattern.sub(lambda m: self.values.get(m[0].casefold(), 'Сотрудник'), text)

    def params(self, data):
        result = data.copy()
        for key in data:
            if key in ('csrfmiddlewaretoken','password','password1','password2','token'):
                continue
            result.setlist(key, [self.originals.get(v,v) for v in data.getlist(key)])
        return result

    def spreadsheet(self, data):
        # Only rewrite textual cells. Numeric amounts, formulas and styles stay intact.
        output = io.BytesIO()
        with ZipFile(io.BytesIO(data)) as book, ZipFile(output,'w',ZIP_DEFLATED) as new:
            for name in book.namelist():
                raw = book.read(name)
                if name.endswith(('.xml','.rels')):
                    text = raw.decode('utf-8')
                    text = re.sub(r'(<(?:\w+:)?t(?:\s[^>]*)?>)([^<]*)(</(?:\w+:)?t>)',
                                  lambda m: m[1]+self.numbers.get(m[2],m[2])+m[3],text)
                    # Never rewrite XML element names, coordinates or style IDs.
                    text = re.sub(r'(?<=>)[^<]+(?=<)', lambda m: self.mask(m[0]) if not m[0].isnumeric() else m[0], text)
                    text = re.sub(r'((?:name|display|tooltip|Target)=")([^"]*)"',
                                  lambda m: m[1]+self.mask(m[2])+'"', text)
                    raw = text.encode()
                new.writestr(name,raw)
        return output.getvalue()


def unavailable():
    return HttpResponse('Данные временно недоступны в режиме обезличивания.', status=503)


def redact(response, aliases):
    if 'Location' in response:
        response['Location'] = aliases.mask(response['Location'])
    disposition = response.get('Content-Disposition','')
    if disposition:
        response['Content-Disposition'] = aliases.mask(disposition)
    kind = response.get('Content-Type','').split(';')[0]
    excel = 'spreadsheetml' in kind or '.xlsx' in disposition.lower()
    if not excel and not (kind.startswith('text/') or kind == 'application/json'):
        if disposition or kind in ('application/pdf','application/zip','application/octet-stream'):
            return unavailable()
        return response
    if response.get('Content-Encoding') or response.status_code == 304:
        return unavailable()
    if response.streaming:
        raw = b''.join(response.streaming_content)
        response.file_to_stream = None
    else:
        raw = response.content
    if excel:
        result = aliases.spreadsheet(raw)
    else:
        text = raw.decode(response.charset)
        if kind == 'text/html':
            def field(match):
                original = html.unescape(match[2])
                return match[1] + html.escape(aliases.fields[original]) if original in aliases.fields else match[0]
            text = re.sub(r'(<input\b(?=[^>]*\bname="(?:full_name|deal_author|first_name|last_name|email|username|personnel_number|employee_code)")[^>]*?\bvalue=")([^"]*)',field,text,re.I)
        if kind == 'text/html' and aliases.numbers:
            text = re.sub(r'(<td data-personnel>\s*|name="personnel_number" value=")(\d+)(?=\s*<|")',
                          lambda m: m[1]+aliases.numbers.get(m[2],m[2]),text)
        result = aliases.mask(text).encode(response.charset)
    if response.streaming:
        response.streaming_content = [result]
    else:
        response.content = result
    response['Content-Length'] = str(len(result))
    for key in ('ETag','Last-Modified','Content-MD5'):
        del response[key]
    add_never_cache_headers(response)
    return response


class BranchPrivacyMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        relevant = request.path_info == '/' or request.path_info.startswith(('/admin_motivation','/accounts/users/',
                    '/accounts/groups/', '/accounts/report-authors/', '/accounts/preview/',
                    '/accounts/directory/', '/accounts/administration/', '/admin/'))
        if not settings.MASK_MOTIVATION_BRANCH or not relevant or not request.user.is_authenticated:
            return self.get_response(request)
        try:
            names = collect()
            if names:
                for key, value in request.session.get('display_authors', {}).items():
                    if is_person_author(value):
                        names.setdefault(value, key)
                aliases = compiled_aliases(tuple(names.items()))
        except Exception:
            log.exception('Unable to prepare branch aliases')
            return unavailable()
        if not names:
            return self.get_response(request)
        try:
            if request.GET:
                request.GET = aliases.params(request.GET)
            if request.method == 'POST' and request.content_type in (
                    'application/x-www-form-urlencoded','multipart/form-data'):
                request.POST = aliases.params(request.POST)
        except Exception:
            log.exception('Unable to prepare branch aliases')
            return unavailable()
        extra = set()
        token = observed.set(extra)
        try:
            response = self.get_response(request)
        finally:
            observed.reset(token)
        try:
            # Only the curator overview displays real names. Keep related
            # directories, rate editors, exports and access errors masked.
            match = getattr(request, 'resolver_match', None)
            if (match and match.url_name == 'motivation_curator_coefficients'
                    and request.method == 'GET' and response.status_code == 200
                    and response.get('Content-Type', '').split(';')[0] == 'text/html'):
                add_never_cache_headers(response)
                return response
            refresh = request.method == 'POST' and response.status_code == 200
            if refresh:
                names.update(collect())
            if extra or refresh:
                additional = {}
                for name in extra:
                    if name not in names and is_person_author(name):
                        alias = 'Сотрудник ' + code(name)
                        names[name] = alias
                        additional[alias] = name
                if additional:
                    request.session['display_authors'] = {**request.session.get('display_authors',{}), **additional}
                if refresh or additional:
                    aliases = compiled_aliases(tuple(names.items()))
            return redact(response, aliases)
        except Exception:
            log.exception('Unable to mask report')
            return unavailable()
