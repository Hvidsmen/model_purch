"""Individual invitations from the portal user editor."""
import logging
from urllib.parse import urlencode

from django.conf import settings
from django.contrib import messages
from django.core.cache import cache
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.mail import send_mail
from django.core.validators import validate_email, URLValidator
from django.template.loader import render_to_string
from django.urls import reverse

from portal.smtp import MailError
from .access import ADMIN, PROJECT_LABELS, role_for
from .sb_access import LEVELS, OWNER_LABEL, level_for

logger = logging.getLogger(__name__)


PROJECT_ROUTES = {
    'motivation': 'index_admin_motivation',
    'purchases': 'scenario_list',
    'dashboards': 'dashboards_index',
    'sales_planning': 'sales_planning_index',
    'split_monitoring': 'split_monitoring_index',
}


def _sections(account, link, role):
    from .planning_sb import section_cards
    groups = set(account.groups.values_list('name', flat=True))
    for card in section_cards(account):
        if not card['allowed']:
            continue
        code = card['code']
        level = level_for(groups, code)
        if code in ('planfact', 'age'):
            right = LEVELS['viewers']
        elif code == 'stock':
            right = 'Доступ проверяет служба распродажи'
        elif code == 'sales' and role != ADMIN and level not in (*LEVELS, 'owners'):
            right = 'Доступ по специальным группам'
        else:
            right = OWNER_LABEL if role == ADMIN or level == 'owners' else LEVELS[level]
        url = card['url']
        yield dict(title=card['title'], role=right, status=card['status'],
                   url=link(url) if url and code != 'stock' else url)


def invitation_projects(account, login_url):
    def link(path):
        return login_url + '?' + urlencode({'next': path})

    for project, route in PROJECT_ROUTES.items():
        role = role_for(account, project)
        if not role:
            continue
        sections = []
        if project == 'split_monitoring' and settings.PLANNING_SB_APPS:
            sections = list(_sections(account, link, role))
        if project == 'sales_planning':
            from .sales_planning_access import scopes
            try:
                groups = scopes(account)
            except PermissionDenied:
                continue
            if groups:
                role += ' · ' + ', '.join(sorted(groups))
        yield dict(title=PROJECT_LABELS[project], role=role, url=link(reverse(route)), sections=sections)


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
    context = dict(name=account.first_name.strip(), login=account.username, instruction=instruction,
                   login_url=url, projects=list(invitation_projects(account, url)))
    body = render_to_string('base/email/invitation.txt', context)
    html = render_to_string('base/email/invitation.html', context)
    try:
        if send_mail('Приглашение на DA портал', body, None, [account.email], html_message=html) != 1:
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
