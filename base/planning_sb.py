"""Portal entry point. Planning checks its own per-module grants on each request."""
import re
from contextlib import closing
from django.core.exceptions import PermissionDenied
from pathlib import Path

from django.conf import settings
from django.contrib.auth.backends import BaseBackend
from django.contrib.auth.models import Group
from django.shortcuts import render
from django.utils.functional import SimpleLazyObject
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe, require_POST

from portal.planning_sb import PREVIOUS
from .access import can_access


class StockPermission(BaseBackend):
    def has_perm(self, user_obj, perm, obj=None):
        return (obj is None and perm == settings.STOCK_AGE_PERMISSION
                and can_access(user_obj, 'split_monitoring_admin'))


PLANS = (
    ('rac', 'RAC', 'План продаж и история согласований'),
    ('vrf', 'VRF', 'Распределение плана VRF'),
    ('prof', 'PROF и PROF ACC', 'Распределение по двум направлениям'),
)
GROUPS = ('planfact_viewers', *(code + suffix for code, *_ in PLANS
                                for suffix in ('_editors', '_owners')))


ADMIN_GROUPS = ('planfact_viewers', *(code + '_owners' for code, *_ in PLANS))


class PlanningAdmin(SimpleLazyObject):
    """Expose Planning grants for this request only, preserving the real user ID."""
    @property
    def groups(self):
        return Group.objects.filter(name__in=ADMIN_GROUPS)


def planning_user(user):
    if can_access(user, 'split_monitoring_admin'):
        return PlanningAdmin(lambda: user)
    return user


@never_cache
@require_safe
def index(request):
    return dashboard(request)


@never_cache
@require_POST
def check_data(request):
    if (not can_access(request.user, 'split_monitoring_admin') or getattr(request, 'portal_preview_user', None)
            or settings.PLANNING_DATA_SOURCE != 'dwh'):
        raise PermissionDenied
    from planning_portal import dwh
    import pyodbc
    checks = {}
    # Only test for an active publication. The report verifies the payload on open.
    sources = {**dwh.VIEWS, 'age': 'pln_test.stock_age_web', 'stock': 'pln_test.liquidation_web'}
    try:
        with closing(dwh.connect()) as db:
            db.timeout = 5
            for key, view in sources.items():
                try:
                    row = db.execute(f'SELECT TOP (1) 1 FROM {view}').fetchone()
                    checks[key] = 'Есть публикация' if row else 'Нет активной публикации'
                except pyodbc.Error:
                    checks[key] = 'Проверьте представление и права чтения'
    except (pyodbc.Error, dwh.Unavailable):
        checks = dict.fromkeys(sources, 'Нет соединения с сервером')
    return dashboard(request, checks)


def dashboard(request, checks=None):
    sql = settings.PLANNING_DATA_SOURCE == 'dwh'
    user = planning_user(request.user)
    groups = set(user.groups.values_list('name', flat=True))
    cards = []

    def add(key, title, description, url, allowed, ready=True):
        status = '' if allowed else 'Нет доступа'
        if allowed and not ready:
            status = 'Не задан адрес службы распродажи' if key == 'stock' else 'Нет локального файла'
        cards.append(dict(title=title, description=description, status=status, check=(checks or {}).get(key),
                          url=url if not status else ''))

    add('planfact', 'План-факт', 'План и фактические показатели продаж', reverse('planfact_portal:report'),
        user.is_superuser or 'planfact_viewers' in groups,
        sql or (Path(settings.PLANFACT_BUNDLE_DIR) / 'index.html').is_file())
    add('age', 'Возраст товарных остатков', 'Сроки хранения и себестоимость товаров',
        reverse('stock_age:report'), user.has_perm(settings.STOCK_AGE_PERMISSION))
    for code, title, description in PLANS:
        add(code, title, description, reverse(code + '_plan:index'),
            groups.intersection({code + '_editors', code + '_owners'}),
            sql or Path(getattr(settings, code.upper() + '_PLAN_FILE')).is_file())
    url = settings.PLANNING_STOCK_URL
    add('stock', 'Распродажа остатков', 'Доступ проверяет центр планирования', url, True,
        re.fullmatch(r'https://[A-Za-z0-9.-]+(:[0-9]+)?/?', url))
    return render(request, 'base/planning_sb.html', {
        'sb_admin': can_access(request.user, 'split_monitoring_admin'),
        'cards': cards, 'revision': settings.PLANNING_REVISION[:12],
        'sql_source': sql, 'upgrade_failed': settings.PLANNING_REVISION == PREVIOUS, 'sb_groups': GROUPS,
    })
