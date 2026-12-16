from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_http_methods

from portal import smtp
from .access import can_access


@never_cache
@require_http_methods(['GET', 'POST'])
@sensitive_post_parameters()
@sensitive_variables()
def smtp_settings(request):
    if (getattr(request, 'portal_preview_user', None) or not can_access(request.user, 'admin')
            or getattr(settings, 'PORTAL_SQLSERVER_TRIAL', False)):
        raise PermissionDenied
    if request.method == 'POST':
        if not request.is_secure():
            raise PermissionDenied
        try:
            action = request.POST.get('action')
            if action == 'save':
                value = request.POST.get('password', '')
                if len(value) > 1024:
                    raise smtp.MailError('Пароль должен содержать не более 1024 символов.')
                smtp.store(value)
                messages.success(request, 'Пароль сохранён. Теперь можно проверить подключение.')
            elif action == 'check':
                smtp.check_login()
                messages.success(request, 'Защищённое подключение и вход SMTP проверены. Письмо не отправлялось.')
            else:
                raise PermissionDenied
        except smtp.MailError as exc:
            messages.error(request, str(exc))
        return redirect('portal_smtp')
    return render(request, 'base/smtp.html', {
        'host': settings.EMAIL_HOST, 'port': settings.EMAIL_PORT, 'sender': settings.EMAIL_HOST_USER,
        'saved': smtp.secret_file().is_file(), 'environment_password': bool(settings.EMAIL_HOST_PASSWORD),
        'secure': request.is_secure(),
    })
