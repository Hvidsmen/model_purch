"""Portal entry point. Planning checks its own per-module grants on each request."""
import json
import re
from contextlib import closing
from django.core.exceptions import PermissionDenied
from pathlib import Path

from django.conf import settings
from django.contrib.auth.backends import BaseBackend
from django.contrib.auth.models import Group
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import render
from django.utils.functional import SimpleLazyObject
from django.urls import get_script_prefix, reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe, require_POST

from portal.planning_sb import PREVIOUS
from . import sb_registry
from .access import can_access
from .sb_access import LEVELS, SALES_ROLES, SECTIONS, group_name, level_for, sales_enabled


class StockPermission(BaseBackend):
    def has_perm(self, user_obj, perm, obj=None):
        return (obj is None and perm == settings.STOCK_AGE_PERMISSION
                and (can_access(user_obj, 'split_monitoring_admin') or
                     (can_access(user_obj, 'split_monitoring') and
                      bool(level_for(set(user_obj.groups.values_list('name', flat=True)), 'age')))))


PLANS = (
    ('rac', 'RAC', 'План продаж и история согласований'),
    ('vrf', 'VRF', 'Распределение плана VRF'),
    ('prof', 'PROF и PROF ACC', 'Распределение по двум направлениям'),
)
# Provision the groups during DA preparation, even if an older active SB
# checkout will only gain the new routes on the subsequent SB-only update.
GROUPS = (
    'planfact_viewers', 'sales_viewers', 'sales_editors', 'sales_owners', *SALES_ROLES,
    *(code + suffix for code, *_ in PLANS for suffix in ('_editors', '_owners')),
)


ADMIN_GROUPS = ('planfact_viewers', *(code + '_owners' for code, *_ in PLANS))


def ensure_section_groups():
    for code in sb_registry.discovered():
        for level in (*LEVELS, 'owners'):
            Group.objects.get_or_create(name=group_name(code, level))


class PlanningAdmin(SimpleLazyObject):
    """Expose Planning grants for this request only, preserving the real user ID."""
    @property
    def groups(self):
        return Group.objects.filter(name__in=ADMIN_GROUPS)


class SectionAdmin(SimpleLazyObject):
    """Keep the administrator's own roles alongside ownership of this section only."""
    def __init__(self, user, owner_group):
        super().__init__(lambda: user)
        self.__dict__['_owner_group'] = owner_group

    @property
    def groups(self):
        return Group.objects.filter(Q(user=self.pk) | Q(name=self._owner_group)).distinct()


class Reader(SimpleLazyObject):
    """Expose the upstream group only for a specific report request."""
    def __init__(self, user, group):
        super().__init__(lambda: user)
        self.__dict__['_read_group'] = group

    @property
    def groups(self):
        return Group.objects.filter(name=self._read_group)


def planning_user(user):
    if can_access(user, 'split_monitoring_admin'):
        return PlanningAdmin(lambda: user)
    return user


def protect_section(request, code):
    user = request.user
    admin = can_access(user, 'split_monitoring_admin')
    if code in sb_registry.discovered():
        level = 'owners' if admin else level_for(set(user.groups.values_list('name', flat=True)), code)
        if not level:
            return JsonResponse({'error': 'Нет доступа к разделу SB.'}, status=403)
        if level == 'viewers' and request.method not in ('GET', 'HEAD', 'OPTIONS'):
            return JsonResponse({'error': 'Доступно только чтение.'}, status=403)
        request.sb_level = level
        if not admin:
            return
        effective = SectionAdmin(user, group_name(code, 'owners'))
    elif admin:
        effective = SectionAdmin(user, 'sales_owners') if code == 'sales' else PlanningAdmin(lambda: user)
    elif code == 'sales':
        # Planning checks its native, additive roles on every endpoint. A
        # sales_viewer must never be translated into a commercial director.
        return
    else:
        level = level_for(set(user.groups.values_list('name', flat=True)), code)
        if level == 'viewers':
            if request.method not in ('GET', 'HEAD', 'OPTIONS'):
                return JsonResponse({'error': 'Доступно только чтение.'}, status=403)
            if code in ('vrf', 'prof'):
                # Reader supplies the upstream editor group to open the report.
                # Do not let that temporary group authorize any downloads.
                if request.resolver_match.kwargs.get('kind'):
                    return JsonResponse({'error': 'Доступно только чтение.'}, status=403)
                request.sb_read_distribution = True
        if code == 'planfact' and level:
            effective = Reader(user, 'planfact_viewers')
        elif code != 'age' and level == 'viewers':
            effective = Reader(user, code + '_editors')
        else:
            return
    if code != 'age':
        request._before_planning_user = user
        request.user = effective


def restrict_distribution_ui(request, response):
    """Keep the shared PROF/VRF editor UI consistent with the read-only grant."""
    content_type = response.get('Content-Type', '')
    if request.resolver_match.url_name == 'data' and content_type.startswith('application/json'):
        data = json.loads(response.content)
        data.update(write=False, locked=True)
        response.content = JsonResponse(data).content
    elif content_type.startswith('text/css'):
        response.write(b'\n#models .excelDownload { display: none !important; }\n')
    else:
        return
    response['Content-Length'] = str(len(response.content))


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
    if sales_enabled():
        sources['sales'] = 'sales_plan.current_release WHERE singleton=1'
    try:
        with closing(dwh.connect()) as db:
            db.timeout = 5
            for key, view in sources.items():
                try:
                    row = db.execute(f'SELECT TOP (1) 1 FROM {view}').fetchone()
                    checks[key] = 'Есть публикация' if row else 'Нет активной публикации'
                except pyodbc.Error:
                    checks[key] = ('Проверьте таблицу sales_plan.current_release и права чтения'
                                   if key == 'sales' else 'Проверьте представление и права чтения')
    except (pyodbc.Error, dwh.Unavailable):
        checks = dict.fromkeys(sources, 'Нет соединения с сервером')
    return dashboard(request, checks)


def section_cards(account, checks=None):
    sql = settings.PLANNING_DATA_SOURCE == 'dwh'
    user = planning_user(account)
    groups = set(user.groups.values_list('name', flat=True))
    cards = []

    def add(key, title, description, url, allowed, ready=True):
        status = '' if allowed else 'Нет доступа'
        if allowed and not ready:
            status = 'Не задан адрес службы распродажи' if key == 'stock' else 'Нет локального файла'
        cards.append(dict(code=key, allowed=bool(allowed), title=title, description=description, status=status, check=(checks or {}).get(key),
                          url=url if not status else ''))

    add('planfact', 'План-факт', 'План и фактические показатели продаж', reverse('planfact_portal:report'),
        user.is_superuser or level_for(groups, 'planfact'),
        sql or (Path(settings.PLANFACT_BUNDLE_DIR) / 'index.html').is_file())
    admin = can_access(account, 'split_monitoring_admin')
    if sales_enabled():
        from sales_planning.access import identity
        allowed = admin or identity(account, getattr(settings, 'SALES_PLANNING_BRANCH_GROUPS', {}))
        add('sales', SECTIONS['sales'], 'Общий план, задания филиалам и согласование',
            reverse('sales_planning:index'), allowed)
    add('age', 'Возраст товарных остатков', 'Сроки хранения и себестоимость товаров',
        reverse('stock_age:report'), user.has_perm(settings.STOCK_AGE_PERMISSION))
    for code, title, description in PLANS:
        add(code, title, description, reverse(code + '_plan:index'),
            level_for(groups, code),
            sql or Path(getattr(settings, code.upper() + '_PLAN_FILE')).is_file())
    for code, section in sb_registry.discovered().items():
        add(code, section.title, section.description, get_script_prefix().rstrip('/') + section.path,
            admin or level_for(groups, code))
    url = settings.PLANNING_STOCK_URL
    add('stock', 'Распродажа остатков', 'Доступ проверяет центр планирования', url,
        admin or level_for(groups, 'stock'),
        re.fullmatch(r'https://[A-Za-z0-9.-]+(:[0-9]+)?/?', url))
    return cards


def dashboard(request, checks=None):
    cards = section_cards(request.user, checks)
    return render(request, 'base/planning_sb.html', {
        'sb_admin': can_access(request.user, 'split_monitoring_admin'),
        'sales_enabled': sales_enabled(),
        'cards': cards, 'revision': settings.PLANNING_REVISION[:12],
        'sql_source': settings.PLANNING_DATA_SOURCE == 'dwh', 'upgrade_failed': settings.PLANNING_REVISION == PREVIOUS,
    })
