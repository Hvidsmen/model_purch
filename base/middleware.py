from django.conf import settings
from django.contrib.auth.views import redirect_to_login
from django.http import JsonResponse
from django.shortcuts import render
from django.urls import reverse
from .access import _report_access, can_access, role_for, REPORT_ROLES, BRANCH_DIRECTOR, MOTIVATION_VIEWER, motivation_viewer_read_request, FINANCIER, financier_read_request, DIRECTOR, MODELER, ANALYST, DEPUTY_DIRECTOR, POLITICIAN


class PortalAccessMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        token = _report_access.set(None)
        try:
            response = self.get_response(request)
            if (getattr(request, 'sb_read_data', False) and response.status_code == 200
                    and response.get('Content-Type', '').startswith('application/json')):
                import json
                data = json.loads(response.content)
                data.update(write=False, locked=True)
                response.content = JsonResponse(data).content
                response['Content-Length'] = str(len(response.content))
            return response
        finally:
            if hasattr(request, '_before_planning_user'):
                request.user = request._before_planning_user
                del request._before_planning_user
            _report_access.reset(token)

    def process_view(self, request, view_func, view_args, view_kwargs):
        module = view_func.__module__
        match = request.resolver_match
        project = None
        if (getattr(match, 'app_name', '') in ('rac_plan', 'vrf_plan', 'prof_plan', 'planfact_portal', 'stock_age')) or module in ('base.planning_sb','base.split_monitoring_views','base.split_monitoring_update_views','stock_age.views'):
            project='split_monitoring'
        elif module.startswith('model_purch.'):
            project = 'purchases'
        elif module.startswith('dashboards.'):
            project = 'dashboards'
        elif module.startswith('admin_motivation.'):
            project = 'motivation'
        elif module.startswith(('PlanningSystem.', 'RefEditor.')) or (match and match.app_name == 'admin'):
            project = 'admin'
        elif not (match and match.url_name == 'index_base'):
            return None
        if project == 'motivation' and request.method in ('GET', 'HEAD') and match and match.url_name in (
            'motivation_reports', 'motivation_shareholder_report', 'motivation_how_calculated',
            'motivation_calculation_guide_2026',
        ):
            _report_access.set({'user': request.user})
        motivation_role = role_for(request.user, 'motivation') if project == 'motivation' else None
        if motivation_role == POLITICIAN:
            request.excel_export_blocked = True
            if request.GET.get('excel') or request.GET.get('export') in ('xlsx', 'xls'):
                return JsonResponse({'error': 'Роль «Политик» не позволяет скачивать отчёты в Excel.'}, status=403)
        if motivation_role in REPORT_ROLES:
            from .report_access import politician_scope, report_kinds
            name = match.url_name if match else None
            account_pages = {'index_base', 'portal_login', 'portal_logout', 'portal_windows_login'}
            personal = name in ('index_admin_motivation', 'motivation_reports', 'motivation_reports_next', 'motivation_moscow_reports', 'motivation_main_plan_report', 'motivation_report_all_2026') or (name == 'motivation_report_next' and (view_kwargs.get('kind') in ('mine', 'team', 'detail', 'deals') or view_kwargs.get('kind') == 'registry' and motivation_role in (BRANCH_DIRECTOR, DEPUTY_DIRECTOR, POLITICIAN))) or (name == 'motivation_report' and view_kwargs.get('kind') in report_kinds(request.user))
            shareholder = name in {'motivation_shareholders','motivation_shareholder_report','motivation_shareholder_status','motivation_how_calculated','motivation_coefficient_details', 'motivation_calculation_guide_2026'}
            personal = personal or shareholder
            branch_tasks = motivation_role == BRANCH_DIRECTOR and name in {'motivation_distributions','motivation_distribution_detail','motivation_preview_director_kpi','motivation_preview_allocation','motivation_sales_employees', 'motivation_backoffice_employees'}
            information = name=='motivation_calculation_guide' and request.method in ('GET','HEAD','OPTIONS')
            static = module == 'django.views.static' and request.path.startswith(settings.STATIC_URL)
            if personal:
                request.personal_report_scope = politician_scope(request.user)
            if not (name in account_pages or information or static or branch_tasks or (personal and request.method in ('GET', 'HEAD', 'OPTIONS') and request.personal_report_scope)):
                if '/api/' in request.path or 'application/json' in request.headers.get('Accept', ''):
                    return JsonResponse({'error': 'Доступны только отчёты в рамках назначенных подразделений и прав.'}, status=403)
                return render(request, 'base/forbidden.html', status=403)
        json_request = (project=='split_monitoring' and request.path.startswith('/card-api/')) or '/api/' in request.path or 'application/json' in request.headers.get('Accept', '') or request.content_type == 'application/json' or (match and match.url_name == 'motivation_coefficient_comparison')
        if not request.user.is_authenticated or not request.user.is_active:
            if json_request:
                return JsonResponse({'error': 'Требуется вход в портал.', 'login_url': reverse('portal_login')}, status=401)
            return redirect_to_login(request.get_full_path(), reverse('portal_login'))
        if project and not can_access(request.user, project):
            if json_request:
                return JsonResponse({'error': 'Ваша роль не разрешает доступ к этому разделу.'}, status=403)
            return render(request, 'base/forbidden.html', status=403)
        if project == 'split_monitoring' and settings.PLANNING_SB_APPS:
            from .sb_access import APPS
            code = APPS.get(match.app_name)
            if code:
                from .planning_sb import protect_section
                return protect_section(request, code)
        if project=='purchases' and role_for(request.user,'purchases')==ANALYST:
            from .purchases_access import read_request
            if not read_request(request):
                if json_request:return JsonResponse({'error':'Аналитик модели закупок: доступны только просмотр и скачивание Excel.'},status=403)
                return render(request,'base/forbidden.html',{'readonly_reason':'Аналитик модели закупок: доступны только просмотр и скачивание Excel.'},status=403)
        if project == 'motivation':
            role = role_for(request.user, 'motivation')
            name = match.url_name if match else None
            decisions = name in {'motivation_reviews', 'motivation_review'}
            if role == MODELER:
                allowed = {'motivation_calculation_guide','index_admin_motivation', 'global_coeff_admin_motivation', 'gb_act', 'sub_act',
                    'coeff_subdivisions_admin_motivation', 'motivation_discount_segments', 'motivation_coefficient_balancing',
                    'motivation_bulk_formula', 'motivation_editor_check', 'motivation_coefficient_edit_log', 'motivation_copy_group', 'motivation_coefficient_coverage', 'motivation_version_payout_threshold','motivation_fallback_formula', 'motivation_coverage_repair', 'motivation_coverage_repair_all', 'motivation_director_coeff_import', 'motivation_curator_matrix_import',
                    'motivation_global_template', 'motivation_subdivision_template', 'motivation_director_directory',
                    'motivation_employee_import', 'motivation_politicians', 'motivation_sales_employees', 'motivation_backoffice_employees',
                    'motivation_directors_global', 'motivation_directors_local', 'motivation_coefficient_comparison',
                    'motivation_main_calculations', 'motivation_moscow_reports', 'motivation_main_plan_report', 'motivation_staff_plan', 'motivation_staff_plan_result', 'motivation_sales_plans', 'motivation_sales_plan', 'motivation_plan_summary', 'motivation_reports', 'motivation_report', 'motivation_reports_next', 'motivation_report_next', 'motivation_report_all_2026', 'motivation_report_integral_2026', 'motivation_report_director_scenarios'}
                if not decisions and name not in allowed:
                    return render(request, 'base/forbidden.html', status=403)
            if role in (DIRECTOR, FINANCIER) and request.method not in ('GET', 'HEAD', 'OPTIONS') and not decisions and name not in {'motivation_report_integral_2026', 'motivation_report_director_scenarios'} and not (role == DIRECTOR and name in {'motivation_distributions','motivation_distribution_detail'}) and not (role == FINANCIER and name in {'motivation_fao_review','motivation_distribution_paid'}) and not motivation_viewer_read_request(request):
                return JsonResponse({'error': 'Изменение модели недоступно. Решения принимаются на странице «На проверке».'}, status=403)
        if project == 'motivation' and role_for(request.user, 'motivation') == FINANCIER and not financier_read_request(request):
            if json_request:
                return JsonResponse({'error': 'Финансист: доступны только утверждённые настройки подразделений, сегменты скидок и отчёты.'}, status=403)
            return render(request, 'base/forbidden.html', status=403)
        if project == 'motivation' and role_for(request.user, 'motivation') == MOTIVATION_VIEWER and not motivation_viewer_read_request(request):
            if json_request:
                return JsonResponse({'error':'Роль «Смотрящий»: разрешён только просмотр мотивации.'},status=403)
            return render(request,'base/forbidden.html',{'readonly_reason':'Роль «Смотрящий»: изменение данных мотивации запрещено.'},status=403)
        return None
