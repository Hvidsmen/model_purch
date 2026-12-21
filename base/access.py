"""Portal roles and access checks shared by views and navigation."""
from contextvars import ContextVar
from django.contrib.auth.models import Group, Permission

ADMIN = 'Администратор'
DIRECTOR = 'Генеральный директор'
LOGISTICIAN = 'Логист'
POLITICIAN = 'Политик'
SALES = 'Продажи'
CURATOR = 'Куратор'
MOTIVATION_VIEWER = 'Смотрящий'
FINANCIER = 'Финансист'
ANALYST = 'Аналитик'
MODELER = 'Моделятор'
PLANNER = 'Планировщик'
MOTIVATION_READONLY_ROLES = (MOTIVATION_VIEWER, FINANCIER)
PERSONAL_ROLES = (POLITICIAN, SALES, CURATOR)
DEPUTY_DIRECTOR = 'Зам. директора'
BRANCH_DIRECTOR = 'Директор'
REPORT_ROLES = (*PERSONAL_ROLES, DEPUTY_DIRECTOR, BRANCH_DIRECTOR)
ROLES = (ADMIN, DIRECTOR, LOGISTICIAN, *PERSONAL_ROLES, DEPUTY_DIRECTOR, BRANCH_DIRECTOR, MOTIVATION_VIEWER, FINANCIER, ANALYST, MODELER)


def grant_admin_permissions(group):
    # Preserve explicit cost grants without including them in the default role.
    group.permissions.add(*Permission.objects.exclude(
        content_type__app_label='base', codename='view_stock_age_cost'
    ).values_list('pk', flat=True))


def ensure_roles(**kwargs):
    from django.conf import settings
    if settings.PLANNING_SB_APPS and getattr(kwargs.get('sender'), 'name', '') == 'base':
        from .planning_sb import GROUPS, ensure_section_groups
        for name in GROUPS:
            Group.objects.get_or_create(name=name)
        ensure_section_groups()
    for name in ROLES:
        group, _ = Group.objects.get_or_create(name=name)
        if name == ADMIN:
            grant_admin_permissions(group)


def legacy_role_for(user):
    if not user.is_authenticated or not user.is_active:
        return None
    if user.is_superuser:
        return ADMIN
    if not hasattr(user, '_portal_role'):
        groups = getattr(user, '_catalog_groups_for_display', None)
        if groups is not None and all('portal_scope' in g._state.fields_cache for g in groups):
            names = [g.name for g in groups if g.name in ROLES]
            inherited = {g.portal_scope.portal_role for g in groups
                         if getattr(g, 'portal_scope', None) and g.portal_scope.portal_role}
        else:
            names = list(user.groups.filter(name__in=ROLES).values_list('name', flat=True))
            inherited = set(user.groups.filter(portal_scope__isnull=False).exclude(portal_scope__portal_role='').values_list('portal_scope__portal_role', flat=True))
        user._portal_role = names[0] if len(names) == 1 else next(iter(inherited)) if not names and len(inherited) == 1 and inherited <= set(ROLES) else None
    return user._portal_role


PROJECT_ROLES = {
    'motivation': (ADMIN, MODELER, DIRECTOR, *REPORT_ROLES, *MOTIVATION_READONLY_ROLES),
    'purchases': (ADMIN, LOGISTICIAN, ANALYST),
    'dashboards': (ADMIN, ANALYST),
    'split_monitoring': (ADMIN, ANALYST),
    'sales_planning': (ADMIN,PLANNER),
}
PROJECT_LABELS = {'motivation': 'Мотивация', 'purchases': 'Модель закупок', 'dashboards': 'Дашборды', 'split_monitoring': 'Портал SB', 'sales_planning':'Модель планирования продаж'}


def legacy_project_role(legacy, project):
    # Existing legacy analysts belong to dashboards. Procurement viewing is an
    # explicit new grant, not additional access for all existing analysts.
    if project in ('split_monitoring','sales_planning'):return None  # Explicit grants for this separate data application.
    if project=='purchases' and legacy==ANALYST:return None
    return legacy if legacy in PROJECT_ROLES[project] else None


# Only read-only report views opt in. Never share decisions between requests,
# preview identities, or users. Keep grants separate from row-level filters.
_report_access = ContextVar('report_access', default=None)


def report_access_snapshot(user):
    snapshot = _report_access.get()
    if snapshot is not None and snapshot['user'] is user:
        return snapshot
    return None


def role_for(user, project=None):
    legacy = legacy_role_for(user)
    if project is None or legacy == ADMIN:
        return legacy
    if not user.is_authenticated or not user.is_active or project not in PROJECT_ROLES:
        return None
    from .models import UserProjectAccess, GroupProjectAccess
    snapshot = report_access_snapshot(user)
    if snapshot is not None:
        if 'personal' not in snapshot:
            snapshot['personal'] = dict(UserProjectAccess.objects.filter(user=user).values_list('project', 'role'))
        if project in snapshot['personal']:
            role = snapshot['personal'][project]
            return role if role in PROJECT_ROLES[project] else None
        if 'groups' not in snapshot:
            snapshot['groups'] = list(GroupProjectAccess.objects.filter(group__user=user).values_list('project', 'role'))
        inherited = [role for key, role in snapshot['groups'] if key == project]
        return _inherited_role(legacy, project, inherited)

    cached = getattr(user, '_prefetched_objects_cache', {})
    personal = next((row for row in cached['project_access'] if row.project == project), None) if 'project_access' in cached else UserProjectAccess.objects.filter(user=user, project=project).first()
    if personal is not None:
        return personal.role if personal.role in PROJECT_ROLES[project] else None
    if 'groups' in cached and all('project_access' in getattr(group, '_prefetched_objects_cache', {}) for group in cached['groups']):
        inherited = [grant.role for group in cached['groups'] for grant in group.project_access.all() if grant.project == project]
    else:
        inherited = list(GroupProjectAccess.objects.filter(group__user=user, project=project).values_list('role', flat=True))
    return _inherited_role(legacy, project, inherited)


def _inherited_role(legacy, project, inherited):
    if inherited:
        roles = {role for role in inherited if role}
        return next(iter(roles)) if len(roles) == 1 and roles <= set(PROJECT_ROLES[project]) else None
    return legacy_project_role(legacy,project)


def can_access(user, project):
    if project == 'admin':
        return role_for(user) == ADMIN
    if project == 'motivation_editor':
        return role_for(user, 'motivation') in (ADMIN, MODELER)
    if project.endswith('_admin'):
        return role_for(user, project[:-6]) == ADMIN
    return role_for(user, project) is not None


def project_role_summary(user):
    return ' · '.join(PROJECT_LABELS[project] + ': ' + role for project in PROJECT_ROLES if (role := role_for(user, project))) or 'Без доступа'



def portal_access(request):
    from django.conf import settings
    motivation_role = role_for(request.user, 'motivation')
    purchases_role = role_for(request.user,'purchases')
    active_project = 'sales_planning' if request.path.startswith('/sales-planning/') else 'motivation' if request.path.startswith('/admin_motivation') else 'purchases' if request.path.startswith('/model_purch/') else 'dashboards' if request.path.startswith('/dashboards/') else 'split_monitoring' if request.path.startswith(('/split-monitoring/','/card-api/','/planning/','/reports/plan-fact/')) else None
    return {'portal_purchases_readonly': purchases_role==ANALYST, 'portal_can_edit_purchases': purchases_role in (ADMIN,LOGISTICIAN), 'portal_can_administer_dashboards': can_access(request.user, 'dashboards_admin'), 'portal_can_administer_motivation': can_access(request.user, 'motivation_admin'), 'ad_auth_enabled': settings.AD_AUTH_ENABLED, 'ad_short_names': settings.AD_SHORT_NAMES and settings.AD_AUTH_METHOD=='ldaps', 'ad_forest_discovery': settings.AD_AUTH_METHOD == 'windows' and settings.AD_FOREST_DISCOVERY, 'ad_netbios_domain': settings.AD_NETBIOS_DOMAIN, 'ad_upn_suffix': settings.AD_UPN_SUFFIX, 'ad_https_ready': request.is_secure(), 'ad_password_login_ready': request.is_secure() or not settings.AD_REQUIRE_HTTPS, 'windows_auth_enabled': settings.WINDOWS_AUTH_ENABLED, 'portal_is_admin': can_access(request.user, 'admin'),
            'portal_can_manage_sales_planning':can_access(request.user,'sales_planning_admin'),
            'portal_can_sales_planning':can_access(request.user,'sales_planning'),
            'planning_sb_installed': bool(settings.PLANNING_SB_APPS),
            'portal_can_split_monitoring': can_access(request.user, 'split_monitoring'),
            'portal_can_dashboards': can_access(request.user, 'dashboards'),
            'portal_can_purchases': purchases_role is not None,
            'portal_can_motivation': can_access(request.user, 'motivation'),
            'portal_can_edit_motivation': can_access(request.user, 'motivation_editor'), 'portal_can_review_motivation': motivation_role in (ADMIN, MODELER, DIRECTOR, FINANCIER), 'portal_motivation_modeler': motivation_role == MODELER, 'portal_financier': motivation_role == FINANCIER, 'politician_fixed_filters': motivation_role == POLITICIAN, 'portal_motivation_landing_reports': motivation_role in (*REPORT_ROLES, FINANCIER),
            'portal_motivation_readonly': motivation_role in (*MOTIVATION_READONLY_ROLES, DIRECTOR), 'portal_can_view_motivation_settings': motivation_role in (ADMIN, MODELER, DIRECTOR, *MOTIVATION_READONLY_ROLES), 'portal_reports_only': motivation_role in REPORT_ROLES, 'portal_can_plan_summary': motivation_role in (ADMIN, MODELER, DIRECTOR, *MOTIVATION_READONLY_ROLES), 'portal_role_label': (role_for(request.user, active_project) or 'Нет доступа') if active_project else ADMIN if can_access(request.user, 'admin') else project_role_summary(request.user)}


def motivation_viewer_read_request(request):
    """The only POST allowed for a viewer is comparison of saved data."""
    if request.method in ('GET','HEAD','OPTIONS'):
        return True
    match=getattr(request,'resolver_match',None)
    if match is None:
        from django.urls import resolve, Resolver404
        try: match=resolve(request.path_info)
        except Resolver404: return False
    if request.method != 'POST' or not match or match.url_name != 'motivation_coefficient_comparison':
        return False
    import json
    try:
        data=json.loads(request.body)
        return isinstance(data,dict) and data.get('action','compare')=='compare' and not any(data.get(key) for key in ('changes','deleted','director_changes'))
    except (ValueError,TypeError,UnicodeDecodeError):
        return False


def financier_read_request(request):
    """Finance can only read approved branch settings, discount segments and reports."""
    match = request.resolver_match
    if match and match.url_name in {'motivation_report_integral_2026', 'motivation_report_director_scenarios'}:
        # Derived report snapshots only; the view never changes coefficient/plan inputs.
        return request.method in ('GET', 'HEAD', 'OPTIONS', 'POST')
    if match and match.url_name in {'motivation_fao_review','motivation_distribution_paid'}:
        return request.method in ('GET','HEAD','OPTIONS','POST')
    if match and match.url_name in {'motivation_reviews', 'motivation_review'}:
        return True
    allowed = {
        'motivation_how_calculated','motivation_coefficient_details', 'motivation_calculation_guide_2026', 'motivation_calculation_guide', 'motivation_distributions', 'motivation_distribution_detail',
        'index_admin_motivation', 'coeff_subdivisions_admin_motivation',
        'motivation_directors_local', 'motivation_discount_segments', 'motivation_coefficient_coverage','motivation_planning_group_rules','motivation_individual_rules',
        'motivation_main_job_monitor', 'motivation_calculation_monitor', 'motivation_prepared_sales_monitor', 'motivation_main_calculations', 'motivation_moscow_reports', 'motivation_main_plan_report', 'motivation_reports', 'motivation_report', 'motivation_plan_summary', 'motivation_reports_next', 'motivation_report_next', 'motivation_report_all_2026',
    }
    return request.method in ('GET', 'HEAD', 'OPTIONS') and bool(match and match.url_name in allowed)


def motivation_scopes(groups):
    from .models import PortalReportGroup, GroupProjectAccess
    assignments = dict(GroupProjectAccess.objects.filter(group__in=groups, project='motivation').values_list('group_id', 'role'))
    scopes = PortalReportGroup.objects.filter(group__in=groups)
    eligible = [scope.pk for scope in scopes if assignments.get(scope.group_id, scope.portal_role) in PROJECT_ROLES['motivation']]
    return PortalReportGroup.objects.filter(pk__in=eligible)


def motivation_editor_required(request):
    from django.core.exceptions import PermissionDenied
    if not can_access(request.user, 'motivation_editor') and not (request.method in ('GET', 'HEAD', 'OPTIONS') and can_access(request.user, 'motivation')):
        raise PermissionDenied

