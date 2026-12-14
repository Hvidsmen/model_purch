"""Authenticated gateway to the separately running, unmodified line-card app."""
import http.client
import json
import logging
import re
from html.parser import HTMLParser
from stock_age.navigation import allowed, tabs
from pathlib import Path
from django.middleware.csrf import get_token
from django.urls import reverse
from django.utils.html import format_html
from urllib.parse import quote
from django.conf import settings
from django.http import HttpResponse,JsonResponse,Http404
from django.shortcuts import render
from django.utils.cache import patch_vary_headers
from django.views.decorators.csrf import csrf_exempt
from .access import role_for,ADMIN
from scripts.split_monitoring_runtime import ensure_running,Unavailable,lock

logger=logging.getLogger(__name__)
MAX_RESPONSE=32*1024*1024


def forward(request,path):
    if path=='/card-api/refresh':
        try:
            with lock(Path(settings.SPLIT_MONITORING_CONFIG).resolve().parent/'refresh.lock'):
                return _forward(request,path)
        except OSError:
            return JsonResponse({'error':'Мониторинг обновляется. Повторите запрос позже.'},status=409)
    return _forward(request,path)


class _BodyFound(Exception):pass


class _BodyParser(HTMLParser):
    def handle_starttag(self,tag,attrs):
        if tag=='body':
            self.position=self.getpos();self.tag=self.get_starttag_text()
            raise _BodyFound()


def admin_toolbar(request,body):
    preview=getattr(request,'portal_preview_user',None)
    admin = role_for(request.user,'split_monitoring') == ADMIN
    show_age = allowed(request.user)
    if not admin and not preview and not show_age:return body
    text=body.decode('utf-8');parser=_BodyParser()
    try:parser.feed(text)
    except _BodyFound:pass
    else:return body
    line,column=parser.position
    # HTMLParser counts LF lines, while str.splitlines also splits U+2028
    # inside compiled JavaScript. Keep insertion outside the verified scripts.
    offset=sum(len(part)+1 for part in text.split('\n')[:line-1])+column+len(parser.tag)
    if preview:
        toolbar=format_html('<nav aria-label="Режим просмотра сотрудника" style="padding:12px 20px;border-bottom:1px solid #ddd;background:#fff7da;font:14px Arial;color:#222">'
            '<strong>Просмотр как {}</strong>. Обновление мониторинга в этом режиме запрещено. '
            'Для обновления сотрудник должен войти под своей учётной записью. '
            '<a href="{}">Вернуться в портал</a></nav>',request.user.get_username(),reverse('index_base'))
    elif admin:
        toolbar=format_html('<nav aria-label="Администрирование мониторинга" style="display:flex;gap:16px;align-items:center;padding:10px 20px;border-bottom:1px solid #ddd;background:#fff;font:14px Arial;color:#222">'
            '<a href="{}">DA портал</a><form action="{}" method="post" style="margin:0"><input type="hidden" name="csrfmiddlewaretoken" value="{}">'
            '<button type="submit">Обновить из GitHub (карточка RAC)</button></form><a href="{}">Обновления мониторинга и ZIP</a></nav>',
            reverse('index_base'),reverse('split_monitoring_updates'),get_token(request),reverse('split_monitoring_updates'))
    else:
        toolbar = ""
    navigation = str(tabs()) if show_age else ""
    return (text[:offset]+str(toolbar)+navigation+text[offset:]).encode('utf-8')


def _forward(request,path):
    try:
        config=ensure_running(settings.SPLIT_MONITORING_CONFIG)
        conn=http.client.HTTPConnection('127.0.0.1',config['port'],timeout=120 if path=='/card-api/refresh' else 30)
        headers={key:request.headers[key] for key in ('Content-Type','Origin','Sec-Fetch-Site','X-Line-Card-Snapshot') if key in request.headers}
        try:
            target=quote(path,safe='/%')+('?' + request.META.get('QUERY_STRING','') if request.META.get('QUERY_STRING') else '')
            conn.request(request.method,target,body=request.body if request.method=='POST' else None,headers=headers)
            upstream=conn.getresponse();body=upstream.read(MAX_RESPONSE+1)
            if len(body)>MAX_RESPONSE:raise Unavailable('Слишком большой ответ мониторинга.')
            response=HttpResponse(body,status=upstream.status,content_type=upstream.getheader('Content-Type','application/octet-stream'))
            for header in ('Content-Length','Content-Disposition','ETag','Last-Modified'):
                if upstream.getheader(header) is not None:response[header]=upstream.getheader(header)
            if path in ('/','/index.html') and request.method=='GET' and upstream.status==200 and 'text/html' in response.get('Content-Type',''):
                response.content=admin_toolbar(request,body)
                response['Content-Length']=str(len(response.content))
                if response.content!=body and response.has_header('ETag'):del response['ETag']
            response['Cache-Control']='private, no-store';response['X-Content-Type-Options']='nosniff'
            patch_vary_headers(response,('Cookie',))
            return response
        finally:conn.close()
    except (Unavailable,OSError,http.client.HTTPException):
        logger.exception('Split monitoring gateway unavailable')
        if path=='/' and request.method in ('GET','HEAD'):
            return render(request,'base/split_monitoring_unavailable.html',{'show_stock_age': allowed(request.user)},status=503)
        return JsonResponse({'error':'Мониторинг временно недоступен. Обратитесь к администратору портала.'},status=503)


def application(request,path=''):
    if request.method not in ('GET','HEAD'):return HttpResponse(status=405,headers={'Allow':'GET, HEAD'})
    if any(piece in ('..','.') or piece.startswith('.') for piece in path.split('/') if piece) or '\\' in path:raise Http404
    # The upstream only serves its verified app/dist, never code or private data.
    return forward(request,'/'+path)


@csrf_exempt
def api(request,path):
    # The shipped client uses JSON POST without Django CSRF tokens. Require
    # an exact same-origin browser Origin in addition to portal session auth.
    # No request can choose an upstream host or access the worker control API.
    readonly=path in ('health','meta') or bool(re.fullmatch(r'snapshot/[0-9a-f]{64}\.json',path))
    if readonly:
        if request.method not in ('GET','HEAD'):return JsonResponse({'error':'Метод не поддерживается.'},status=405)
    elif path in ('card','refresh'):
        if request.method!='POST':return JsonResponse({'error':'Используйте POST.'},status=405)
        if request.headers.get('Origin')!=request.scheme+'://'+request.get_host() or request.headers.get('Sec-Fetch-Site')=='cross-site':
            return JsonResponse({'error':'Запрос с другого сайта запрещён.'},status=403)
        if path=='refresh' and (role_for(request.user,'split_monitoring')!=ADMIN or getattr(request,'portal_preview_user',None)):
            return JsonResponse({'error':'Обновление из базы доступно администратору мониторинга.'},status=403)
        if not request.content_type.lower().startswith('application/json'):
            return JsonResponse({'error':'Ожидается application/json.'},status=415)
        try:
            if int(request.META.get('CONTENT_LENGTH') or 0)>20000:return JsonResponse({'error':'Запрос слишком велик.'},status=413)
            if len(request.body)>20000:return JsonResponse({'error':'Запрос слишком велик.'},status=413)
            if not isinstance(json.loads(request.body or b'{}'),dict):raise ValueError()
        except (ValueError,UnicodeDecodeError):return JsonResponse({'error':'Некорректный JSON.'},status=400)
    else:raise Http404
    return forward(request,'/card-api/'+path)
