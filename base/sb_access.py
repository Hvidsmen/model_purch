"""Section grants for the embedded Planning applications."""
from django.conf import settings
from django.contrib import messages
from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.auth.models import Group, User
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Prefetch, Q
from django.http import HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from .access import ADMIN, ANALYST, can_access, role_for
from .models import GroupProjectAccess, UserProjectAccess
from . import sb_registry
from .sb_registry import SECTIONS

PROJECT = 'split_monitoring'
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


def sections():
    result = {code: title for code, title in SECTIONS.items() if code != 'sales' or sales_enabled()}
    result.update((code, section.title) for code, section in sb_registry.discovered().items())
    return result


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


def discovered_group_label(name):
    if name.startswith('sb_'):
        code, _, level = name[3:].rpartition('_')
        section = sb_registry.discovered().get(code)
        if section and level in (*LEVELS, 'owners'):
            return f'Портал SB · {section.title} · {LEVELS.get(level, OWNER_LABEL)}'
    return ''


def is_sb_group(name):
    return (name in GROUP_LABELS or bool(discovered_group_label(name)) or bool(sales_scope(name))
            or name in getattr(settings, 'SALES_PLANNING_BRANCH_GROUPS', {}))


def group_label(name):
    scope = sales_scope(name)
    if scope:
        return f'Портал SB · Планирование продаж · {scope}'
    return GROUP_LABELS.get(name) or discovered_group_label(name) or name


def level_for(names, code):
    if code in PLANS and code + '_owners' in names:
        return 'owners'
    if code in sb_registry.discovered() and group_name(code, 'owners') in names:
        return 'owners'
    for level in ('editors', 'viewers'):
        if group_name(code, level) in names:
            return level
    if code == 'sales':
        mapped = getattr(settings, 'SALES_PLANNING_BRANCH_GROUPS', {})
        if any(name in SALES_ROLES or sales_scope(name) or mapped.get(name) for name in names):
            return 'special'
    return ''


def tree(catalog, *, accounts=None):
    admins, unassigned = [], []
    branches = {}
    for code, title in sections().items():
        branches[code] = dict(code=code, title=title, count=0, discovered=code in sb_registry.discovered(), levels={
            key: dict(key=key, title=label, users=[]) for key, label in LEVELS.items()})
    for user in catalog:
        if user.catalog_assignments[PROJECT] == ADMIN:
            admins.append(user)
            continue
        names = {group.name for group in user.groups.all()}
        assigned = False
        for code, section in branches.items():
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
    if accounts is None:
        accounts = User.objects.filter(is_active=True).only('first_name', 'last_name', 'username').order_by(
            'last_name', 'first_name', 'username')
    return dict(sb_sections=list(branches.values()), sb_admins=admins, sb_unassigned=unassigned, sb_accounts=accounts)


def _require_delegation(request):
    preview = getattr(request, 'portal_preview_user', None)
    if preview and (preview.pk != request.user.pk or not can_access(request.portal_actor, 'admin')):
        raise PermissionDenied
    if (not settings.PLANNING_SB_APPS
            or request.GET.getlist('project') != [PROJECT] or set(request.GET) - {'project', 'section', 'q'}
            or role_for(request.user, PROJECT) != ADMIN):
        raise PermissionDenied
    if request.method == 'POST':
        fields = {'sb_section', 'sb_account', 'sb_level', 'previous', 'csrfmiddlewaretoken'}
        if ('sb_section' not in request.POST or set(request.POST) - fields
                or any(len(values) != 1 for _, values in request.POST.lists())):
            raise PermissionDenied


@never_cache
def delegated_users(request):
    if request.method == 'POST':
        return assign(request)
    _require_delegation(request)
    query = request.GET.get('q', '').strip()[:150]
    words = query.casefold().replace('ё', 'е').split()
    # Only names and logins go to the picker. Prefetch just the SB grants
    # needed by role_for, including inherited administration and denials.
    groups = Group.objects.select_related('portal_scope').prefetch_related(Prefetch(
        'project_access', queryset=GroupProjectAccess.objects.filter(project=PROJECT)))
    users = User.objects.filter(is_active=True).only(
        'username', 'first_name', 'last_name', 'is_active', 'is_superuser'
    ).prefetch_related(
        Prefetch('groups', queryset=groups),
        Prefetch('project_access', queryset=UserProjectAccess.objects.filter(project=PROJECT)),
    ).order_by('last_name', 'first_name', 'username')
    catalog, accounts = [], []
    for user in users:
        user._catalog_groups_for_display = user.groups.all()
        role = role_for(user, PROJECT)
        if not role and (user.project_access.all() or any(g.project_access.all() for g in user.groups.all())):
            continue
        if role != ADMIN:
            accounts.append(user)
        name = f'{user.get_full_name()} {user.username}'.casefold().replace('ё', 'е')
        if role and all(word in name for word in words):
            user.catalog_assignments = {PROJECT: role}
            catalog.append(user)
    preview_action = None
    if getattr(request, 'portal_preview_user', None):
        preview_action = reverse('portal_preview_sb_permissions', args=[request.user.pk]) + f'?project={PROJECT}'
    return render(request, 'base/sb_permissions.html', {
        'catalog': catalog, 'query': query, 'sb_delegated': True,
        'sb_preview_action': preview_action,
        **tree(catalog, accounts=accounts),
    })


@require_POST
@transaction.atomic
def assign(request, *, preview_target_id=None):
    # Never accept a preview form after switching profiles or leaving preview.
    preview = getattr(request, 'portal_preview_user', None)
    if preview_target_id != getattr(preview, 'pk', None):
        raise PermissionDenied
    delegated = preview is not None or role_for(request.user) != ADMIN
    if delegated:
        _require_delegation(request)
    code, level = request.POST.get('sb_section'), request.POST.get('sb_level')
    pk = request.POST.get('sb_account', '')
    titles = sections()
    if (code not in titles or level not in (*LEVELS, 'remove')
            or not pk.isdecimal() or len(pk) > 19 or int(pk) > 2**63 - 1):
        return HttpResponseBadRequest('Проверьте раздел, сотрудника и уровень доступа.')
    user = get_object_or_404(User.objects.select_for_update(), pk=pk)
    role = role_for(user, PROJECT)
    names = set(user.groups.values_list('name', flat=True))
    previous = level_for(names, code)
    groups = [group_name(code, key) for key in LEVELS]
    # A generic access group may carry unrelated roles or permissions.
    linked = Group.objects.filter(name__in=groups)
    shared = (Q(project_access__isnull=False) | Q(permissions__isnull=False)
              | (Q(portal_scope__isnull=False) & ~Q(portal_scope__portal_role='')))
    if delegated:
        shared |= Q(portal_scope__employee_type__isnull=False) | Q(portal_scope__subdivisions__isnull=False)
    # Branch mappings can refer to a group that will only be created on first grant.
    mapped = getattr(settings, 'SALES_PLANNING_BRANCH_GROUPS', {})
    if (delegated and any(name in mapped for name in groups)) or linked.filter(shared).exists():
        hint = 'Обратитесь к администратору DA.' if delegated else 'Проверьте её настройки в группах пользователей.'
        messages.warning(request, 'Группа связана с другими правами. ' + hint)
    elif delegated and (not user.is_active or role == ADMIN or user.pk == request.user.pk):
        messages.warning(request, 'Менять права администраторов и отключённых сотрудников может только администратор DA.')
    elif delegated and not role and (user.project_access.filter(project=PROJECT).exists()
                                     or user.groups.filter(project_access__project=PROJECT).exists()):
        messages.warning(request, 'Доступ к SB ограничен в настройках пользователя или группы. Обратитесь к администратору DA.')
    elif delegated and not role and (any(level_for(names, key) for key in titles)
                                     or user.has_perm(settings.STOCK_AGE_PERMISSION)):
        # Enabling the project would also activate pre-existing grants outside this section.
        messages.warning(request, 'У сотрудника уже есть отдельные права SB. Для открытия проекта обратитесь к администратору DA.')
    elif role == ADMIN or previous == 'owners' or (previous == 'special' and level == 'remove'):
        hint = 'Обратитесь к администратору DA.' if delegated else 'Управляйте им в карточке пользователя.'
        messages.warning(request, 'У сотрудника уже есть расширенный доступ. ' + hint)
    elif level != 'remove' and not user.is_active:
        messages.warning(request, 'Учётная запись отключена.')
    elif level != 'remove' and not role and user.project_access.filter(project=PROJECT).exists():
        messages.warning(request, 'В карточке сотрудника запрещён доступ к SB. Сначала измените роль проекта.')
    elif level == 'remove' and (previous not in LEVELS or request.POST.get('previous') != previous):
        messages.warning(request, 'Права уже изменились. Проверьте текущий уровень.')
    else:
        if level != 'remove' and not role:
            UserProjectAccess.objects.create(user=user, project=PROJECT, role=ANALYST)
        user.groups.remove(*linked)
        if level != 'remove':
            group, _ = Group.objects.get_or_create(name=group_name(code, level))
            user.groups.add(group)
        if preview:
            before = LEVELS.get(previous, 'Специальные права' if previous == 'special' else 'Нет назначения')
            after = LEVELS.get(level, 'Доступ снят')
            LogEntry.objects.log_actions(
                user_id=request.portal_actor.pk, queryset=[user], action_flag=CHANGE,
                change_message=f'Портал SB · {titles[code]} ({code}) · {before} → {after}. '
                               f'Просмотр как {preview.username} (ID {preview.pk}).',
            )
        messages.success(request, f"{titles[code]} · {user.username} · {LEVELS.get(level, 'Доступ снят')}")
    return redirect(reverse('portal_users') + f'?project={PROJECT}&section={code}#sb-{code}')
