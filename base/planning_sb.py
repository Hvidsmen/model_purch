"""Portal entry point. Planning checks its own per-module grants on each request."""
import re
from pathlib import Path

from django.conf import settings
from django.contrib.auth.backends import BaseBackend
from django.contrib.auth.models import Group
from django.shortcuts import render
from django.utils.functional import SimpleLazyObject
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from portal.planning_sb import REVISION
from .access import can_access


class StockPermission(BaseBackend):
    def has_perm(self, user_obj, perm, obj=None):
        return (obj is None and perm == settings.STOCK_AGE_PERMISSION
                and can_access(user_obj, 'admin'))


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
    if can_access(user, 'admin'):
        return PlanningAdmin(lambda: user)
    return user


@never_cache
@require_safe
def index(request):
    user = planning_user(request.user)
    groups = set(user.groups.values_list('name', flat=True))
    cards = []

    def add(title, description, url, allowed, ready=True):
        status = 'Нет доступа' if not allowed else 'Ожидает подключения данных' if not ready else ''
        cards.append(dict(title=title, description=description, status=status,
                          url=url if not status else ''))

    add('План-факт', 'План и фактические показатели продаж', reverse('planfact_portal:report'),
        user.is_superuser or 'planfact_viewers' in groups,
        (Path(settings.PLANFACT_BUNDLE_DIR) / 'index.html').is_file())
    add('Возраст товарных остатков', 'Сроки хранения и себестоимость товаров',
        reverse('stock_age:report'), user.has_perm(settings.STOCK_AGE_PERMISSION))
    for code, title, description in PLANS:
        add(title, description, reverse(code + '_plan:index'),
            groups.intersection({code + '_editors', code + '_owners'}),
            Path(getattr(settings, code.upper() + '_PLAN_FILE')).is_file())
    url = settings.PLANNING_STOCK_URL
    add('Распродажа остатков', 'Доступ проверяет центр планирования', url, True,
        re.fullmatch(r'https://[A-Za-z0-9.-]+(:[0-9]+)?/?', url))
    return render(request, 'base/planning_sb.html', {
        'cards': cards, 'revision': REVISION[:12], 'sb_groups': GROUPS,
    })
