"""Section grants for the embedded Planning applications."""
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.models import Group, User
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse

from .access import ADMIN, ANALYST, role_for
from .models import UserProjectAccess

PROJECT = 'split_monitoring'
SECTIONS = {
    'planfact': 'План-факт',
    'sales': 'Планирование продаж',
    'age': 'Возраст товарных остатков',
    'vrf': 'VRF',
    'stock': 'Распродажа остатков',
    'prof': 'PROF и PROF ACC',
    'rac': 'RAC',
}
APPS = {'rac_plan': 'rac', 'vrf_plan': 'vrf', 'prof_plan': 'prof',
        'planfact_portal': 'planfact', 'stock_age': 'age', 'sales_planning': 'sales'}
PLANS = ('rac', 'vrf', 'prof', 'sales')
LEVELS = {'viewers': 'Чтение', 'editors': 'Изменение'}
SALES_ROLES = {
    'sales_budget': 'Бюджетное согласование',
    'sales_products': 'Управление продуктами',
    'sales_logistics': 'Снабжение',
    'sales_finance': 'Финансы',
    'sales_channel:dealer': 'Канал · Дилерский',
    'sales_channel:retail': 'Канал · Розница',
    'sales_channel:ecomm': 'Канал · Электронная торговля',
    'sales_channel:dpp': 'Канал · ДПП',
    'sales_channel:other': 'Канал · Прочие',
    'sales_pm:rac': 'Продуктовый менеджер · RAC',
    'sales_pm:systems': 'Продуктовый менеджер · Системы',
    'sales_pm:cloud': 'Продуктовый менеджер · Облако',
    'sales_pm:other_goods': 'Продуктовый менеджер · Прочие товары',
}


def sales_enabled():
    return 'sales_planning' in settings.PLANNING_SB_APPS


def group_name(code, level):
    # Existing Planning editor and plan-fact memberships remain authoritative.
    if code == 'sales' or (code in PLANS and level == 'editors') or (code, level) == ('planfact', 'viewers'):
        return f'{code}_{level}'
    return f'sb_{code}_{level}'


OWNER_LABEL = 'Владелец'
GROUP_LABELS = {
    group_name(code, level): f'Портал SB · {section} · {title}'
    for code, section in SECTIONS.items() for level, title in LEVELS.items()
}
GROUP_LABELS.update({f'{code}_owners': f'Портал SB · {SECTIONS[code]} · {OWNER_LABEL}' for code in PLANS})
GROUP_LABELS['Split. Планирование'] = 'Портал SB · Планирование'
GROUP_LABELS.update({name: f'Портал SB · Планирование продаж · {label}' for name, label in SALES_ROLES.items()})


def sales_scope(name):
    prefix, _, value = name.partition(':')
    if prefix in ('sales_branch', 'sales_category') and value.strip():
        return ('Филиал' if prefix == 'sales_branch' else 'Категория') + ' · ' + value.strip()
    return ''


def is_sb_group(name):
    return name in GROUP_LABELS or bool(sales_scope(name)) or name in getattr(settings, 'SALES_PLANNING_BRANCH_GROUPS', {})


def group_label(name):
    scope = sales_scope(name)
    if scope:
        return f'Портал SB · Планирование продаж · {scope}'
    return GROUP_LABELS.get(name, name)


def level_for(names, code):
    if code in PLANS and code + '_owners' in names:
        return 'owners'
    for level in ('editors', 'viewers'):
        if group_name(code, level) in names:
            return level
    if code == 'sales':
        mapped = getattr(settings, 'SALES_PLANNING_BRANCH_GROUPS', {})
        if any(name in SALES_ROLES or sales_scope(name) or mapped.get(name) for name in names):
            return 'special'
    return ''


def tree(catalog):
    admins, unassigned = [], []
    sections = {}
    for code, title in SECTIONS.items():
        if code == 'sales' and not sales_enabled():
            continue
        sections[code] = dict(code=code, title=title, count=0, levels={
            key: dict(key=key, title=label, users=[]) for key, label in LEVELS.items()})
    for user in catalog:
        if user.catalog_assignments[PROJECT] == ADMIN:
            admins.append(user)
            continue
        names = {group.name for group in user.groups.all()}
        assigned = False
        for code, section in sections.items():
            level = level_for(names, code)
            if level == 'owners':
                section['levels'].setdefault('owners', dict(key='owners', title=OWNER_LABEL, users=[]))
            if level == 'special':
                section['levels'].setdefault('special', dict(key='special', title='Специальные группы', users=[]))
            if level:
                section['levels'][level]['users'].append(user)
                section['count'] += 1
                assigned = True
        if not assigned:
            unassigned.append(user)
    return dict(sb_sections=list(sections.values()), sb_admins=admins, sb_unassigned=unassigned,
                sb_accounts=User.objects.filter(is_active=True).only('first_name', 'last_name', 'username')
                .order_by('last_name', 'first_name', 'username'))


@transaction.atomic
def assign(request):
    if getattr(request, 'portal_preview_user', None) or role_for(request.user) != ADMIN:
        raise PermissionDenied
    code, level = request.POST.get('sb_section'), request.POST.get('sb_level')
    pk = request.POST.get('sb_account', '')
    if (code not in SECTIONS or (code == 'sales' and not sales_enabled())
            or level not in (*LEVELS, 'remove') or not pk.isdecimal()):
        return HttpResponseBadRequest('Проверьте раздел, сотрудника и уровень доступа.')
    user = get_object_or_404(User.objects.select_for_update(), pk=pk)
    role = role_for(user, PROJECT)
    names = set(user.groups.values_list('name', flat=True))
    previous = level_for(names, code)
    groups = [group_name(code, key) for key in LEVELS]
    # A generic access group may carry unrelated roles or permissions.
    linked = Group.objects.filter(name__in=groups)
    if (linked.filter(project_access__isnull=False).exists() or linked.filter(permissions__isnull=False).exists()
            or linked.filter(portal_scope__isnull=False).exclude(portal_scope__portal_role='').exists()):
        messages.warning(request, 'Группа связана с другими правами. Проверьте её настройки в группах пользователей.')
    elif role == ADMIN or previous == 'owners' or (previous == 'special' and level == 'remove'):
        messages.warning(request, 'У сотрудника уже есть расширенный доступ. Управляйте им в карточке пользователя.')
    elif level != 'remove' and not user.is_active:
        messages.warning(request, 'Учётная запись отключена.')
    elif level != 'remove' and not role and user.project_access.filter(project=PROJECT).exists():
        messages.warning(request, 'В карточке сотрудника запрещён доступ к SB. Сначала измените роль проекта.')
    elif level == 'remove' and request.POST.get('previous') != previous:
        messages.warning(request, 'Права уже изменились. Проверьте текущий уровень.')
    else:
        if level != 'remove' and not role:
            UserProjectAccess.objects.create(user=user, project=PROJECT, role=ANALYST)
        user.groups.remove(*linked)
        if level != 'remove':
            group, _ = Group.objects.get_or_create(name=group_name(code, level))
            user.groups.add(group)
        messages.success(request, f"{SECTIONS[code]} · {user.username} · {LEVELS.get(level, 'Доступ снят')}")
    return redirect(reverse('portal_users') + f'?project={PROJECT}&section={code}#sb-{code}')
