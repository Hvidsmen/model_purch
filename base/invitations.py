"""Individual invitations from the portal user editor."""
import logging

from django.conf import settings
from django.contrib import messages
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.core.validators import validate_email, URLValidator
from django.urls import reverse

from portal.smtp import MailError

logger = logging.getLogger(__name__)


def invite(request, account):
    if not account.is_active:
        messages.error(request, 'Приглашение не отправлено. Учётная запись отключена.')
        return
    try:
        validate_email(account.email)
    except ValidationError:
        messages.error(request, 'Сначала сохраните корректный адрес электронной почты сотрудника.')
        return
    if getattr(settings, 'PORTAL_SQLSERVER_TRIAL', False):
        messages.error(request, 'Отправка приглашений отключена в тестовом профиле MSSQL.')
        return
    url = settings.PORTAL_PUBLIC_URL.rstrip('/') + reverse('portal_login')
    try:
        URLValidator(schemes=['https'])(url)
    except ValidationError:
        messages.error(request, 'Проверьте HTTPS-адрес портала в PORTAL_PUBLIC_URL.')
        return
    key = f'portal-invite:{account.pk}'
    if not cache.add(key, True, timeout=60):
        messages.warning(request, 'Приглашение уже отправляли. Повторить можно через минуту.')
        return
    instruction = ('Введите свой рабочий пароль Windows.' if '\\' in account.username
                   else 'Введите пароль от портала. Если вы его не знаете, обратитесь к администратору.')
    body = (f'Здравствуйте!\n\nВас приглашают на DA портал.\n\n'
            f'Откройте страницу входа {url}\n'
            f'Ваш логин — {account.username}\n{instruction}\n\n'
            'После входа выберите нужный раздел на главной странице. '
            'Если раздел недоступен, обратитесь к администратору портала.')
    try:
        if send_mail('Приглашение на DA портал', body, None, [account.email]) != 1:
            raise MailError('Почтовый сервер не подтвердил отправку.')
    except (MailError, OSError, UnicodeError, ValueError) as error:
        cache.delete(key)
        logger.warning('Invitation failed actor=%s target=%s error=%s',
                       request.user.pk, account.pk, type(error).__name__)
        hint = str(error) if isinstance(error, MailError) else 'Проверьте адрес и настройки «Почта SMTP».'
        messages.error(request, 'Приглашение не отправлено. ' + hint)
        return
    logger.info('Invitation sent actor=%s target=%s', request.user.pk, account.pk)
    messages.success(request, f'Приглашение отправлено на {account.email}.')
