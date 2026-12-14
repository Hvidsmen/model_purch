import gzip
import zlib

import pyodbc
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.utils.cache import patch_vary_headers
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from . import release, store
from .navigation import allowed, tabs


@never_cache
@login_required
@require_GET
def report(request):
    if not allowed(request.user):
        raise PermissionDenied
    version = release.current()
    if not version:
        return HttpResponse("Администратору нужно установить отчёт в разделе обновлений мониторинга.", status=503)
    if request.GET.get("data") == "1":
        try:
            data = store.payload()
            if not data:
                raise ValueError
            compressed = "gzip" in [s.strip().lower() for s in request.headers.get("Accept-Encoding", "").split(",")]
            body = data if compressed else gzip.decompress(data)
        except (pyodbc.Error, ValueError, OSError, EOFError, zlib.error):
            return HttpResponse("Срез временно недоступен.", status=503)
        response = HttpResponse(body, content_type="application/json; charset=utf-8")
        if compressed:
            response["Content-Encoding"] = "gzip"
        patch_vary_headers(response, ("Accept-Encoding", "Cookie"))
    else:
        try:
            html = (release.directory() / (version + ".html")).read_text("utf-8")
        except (OSError, UnicodeError):
            return HttpResponse("Отчёт временно недоступен.", status=503)
        response = HttpResponse(html.replace("<body>", "<body>" + str(tabs(active=True)), 1))
    response["X-Content-Type-Options"] = "nosniff"
    return response
