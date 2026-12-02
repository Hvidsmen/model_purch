"""Motivation sidebar groups; visibility follows existing role/context flags."""
from django.urls import reverse


def menu(context):
    request=context.get('request');route=getattr(getattr(request,'resolver_match',None),'url_name','') or ''
    role=context.get('portal_role_label');groups=[]
    def link(label,url,active=False,**extra):return dict(label=label,url=reverse(url),active=active,**extra)
    def group(key,label,items,active):
        if items:groups.append(dict(key=key,label=label,items=items,active=active))
    admin=context.get('portal_can_administer_motivation');personal=context.get('portal_reports_only');finance=context.get('portal_financier')
    calc=[]
    if admin:calc.append(link('Основной расчёт · 2026 / 2027','motivation_main_calculations',route in ('motivation_main_calculations','motivation_shareholders','motivation_staff_plan','motivation_staff_plan_result')))
    if not admin and context.get('portal_can_edit_motivation'):
        item=link('Плановый расчёт · 2027','motivation_main_calculations',route=='motivation_main_calculations');item['url']+='?year=2027';calc.append(item)
    if not personal and not finance:calc.append(link('Планы продаж','motivation_sales_plans',route.startswith('motivation_sales_plan')))
    if admin:calc.append(link('Выгрузка в DWH','loader_motive',route=='loader_motive'))
    group('calculation','Расчёт',calc,any(i['active'] for i in calc))
    coefficients=[]
    if not personal:
        if not finance:coefficients.append(link('Глобальные','global_coeff_admin_motivation',route in ('global_coeff_admin_motivation','gb_act')))
        coefficients.append(dict(label='По подразделениям',branches=True,active=bool(context.get('sub')) or route in ('coeff_subdivisions_admin_motivation','motivation_directors_local')))
        if context.get('portal_can_view_motivation_settings'):
            segments=link('Сегменты скидок','motivation_discount_segments',route=='motivation_discount_segments')
            version=context.get('selected_version')
            if version:segments['url']+='?version='+str(version.pk)
            coefficients.append(segments)
    if role in ('Администратор','Моделятор','Генеральный директор','Финансист','Смотрящий'):
        from django.urls import NoReverseMatch
        try:curators=link('Кураторы','motivation_curator_coefficients',route in ('motivation_curator_coefficients','motivation_curator_rates'))
        except NoReverseMatch:curators=link('Кураторы','motivation_curators',route=='motivation_curator_rates')
        coefficients.insert(-1 if coefficients and coefficients[-1]['label']=='Сегменты скидок' else len(coefficients),curators)
    group('coefficients','Коэффициенты',coefficients,any(i['active'] for i in coefficients) or route.startswith(('motivation_coefficient_','motivation_directors_','motivation_bulk_','motivation_copy_')))
    payments=[]
    if role in ('Администратор','Финансист'):payments.append(link('Проверка ОЗС ФАО','motivation_fao_review',route=='motivation_fao_review'))
    if role in ('Администратор','Генеральный директор','Директор','Финансист'):payments.append(link('Распределение премий','motivation_distributions',route in ('motivation_distributions','motivation_distribution_detail')))
    group('payments','Проверка и выплаты',payments,any(i['active'] for i in payments))
    shareholder=route in ('motivation_shareholder_report','motivation_shareholder_status')
    report_route=route in ('motivation_reports','motivation_reports_next')
    report_year=getattr(request,'GET',{}).get('year','2026')
    reports=[]
    if admin or role!='Моделятор':
        item=link('2026','motivation_reports',shareholder or report_route and report_year=='2026')
        item['url']+='?year=2026';reports.append(item)
    item=link('2027','motivation_reports',route=='motivation_main_plan_report' or report_route and report_year=='2027')
    item['url']+='?year=2027';reports.append(item)
    from .shareholder_access import can_view
    moscow=[]
    can_moscow=not personal
    if personal and request is not None and getattr(request.user,'is_authenticated',False):
        from base.report_access import politician_scope
        from .subdivision_aliases import canonical,mapping
        scope=politician_scope(request.user) or {};branches=scope.get('subdivision',[]);branches=[branches] if isinstance(branches,str) else branches
        can_moscow='Д-Москва' in [canonical(n,mapping()) for n in branches]
    if admin:moscow.append(link('Расчёт · IV квартал и год','motivation_calculations',route=='motivation_calculations'))
    if can_moscow:
        report_active=route in ('motivation_moscow_reports','motivation_report_next')
        children=[]
        if request is not None and getattr(request.user,'is_authenticated',False):
            from .reports_next import available
            current_kind=getattr(request.resolver_match,'kwargs',{}).get('kind')
            children=[link('Все отчёты','motivation_moscow_reports',route=='motivation_moscow_reports')]
            children.extend(dict(label=title[0],url=reverse('motivation_report_next',args=[kind]),
                active=route=='motivation_report_next' and current_kind==kind) for kind,title in available(request.user).items())
        reports.append(link('Д-Москва 2026','motivation_moscow_reports',report_active,children=children))
    group('moscow_2026','Д-Москва 2026',moscow,any(i['active'] for i in moscow))
    group('reports','Отчёты',reports,any(i['active'] for i in reports))
    return groups
