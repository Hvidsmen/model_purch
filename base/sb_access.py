"""Section grants for the embedded Planning applications."""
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
    'age': 'Возраст товарных остатков',
    'vrf': 'VRF',
    'stock': 'Распродажа остатков',
    'prof': 'PROF и PROF ACC',
    'rac': 'RAC',
}
APPS = {'rac_plan': 'rac', 'vrf_plan': 'vrf', 'prof_plan': 'prof',
        'planfact_portal': 'planfact', 'stock_age': 'age'}
PLANS = ('rac', 'vrf', 'prof')
LEVELS = {'viewers': 'Чтение', 'editors': 'Изменение'}


def group_name(code, level):
    # Existing Planning editor and plan-fact memberships remain authoritative.
    if (code in PLANS and level == 'editors') or (code, level) == ('planfact', 'viewers'):
        return f'{code}_{level}'
    return f'sb_{code}_{level}'


OWNER_LABEL = 'Владелец'
GROUP_LABELS = {
    group_name(code, level): f'Портал SB · {section} · {title}'
    for code, section in SECTIONS.items() for level, title in LEVELS.items()
}
GROUP_LABELS.update({f'{code}_owners': f'Портал SB · {SECTIONS[code]} · {OWNER_LABEL}' for code in PLANS})
GROUP_LABELS['Split. Планирование'] = 'Портал SB · Планирование'


def group_label(name):
    return GROUP_LABELS.get(name, name)


def level_for(names, code):
    if code in PLANS and code + '_owners' in names:
        return 'owners'
    for level in ('editors', 'viewers'):
        if group_name(code, level) in names:
            return level
    return ''


def tree(catalog):
    admins, unassigned = [], []
    sections = {}
    for code, title in SECTIONS.items():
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
    if code not in SECTIONS or level not in (*LEVELS, 'remove') or not pk.isdecimal():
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
    elif role == ADMIN or previous == 'owners':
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
