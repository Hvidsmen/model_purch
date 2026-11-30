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
    if admin:calc.append(link('Задания расчёта','motivation_calculations',route=='motivation_calculations'))
    if not personal and not finance:calc.append(link('Планы продаж','motivation_sales_plans',route.startswith('motivation_sales_plan')))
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
    if context.get('portal_can_review_motivation'):payments.append(link('На проверке','motivation_reviews',route in ('motivation_reviews','motivation_review')))
    if role in ('Администратор','Финансист'):payments.append(link('Проверка ОЗС ФАО','motivation_fao_review',route=='motivation_fao_review'))
    if role in ('Администратор','Генеральный директор','Директор','Финансист'):payments.append(link('Распределение премий','motivation_distributions',route in ('motivation_distributions','motivation_distribution_detail')))
    group('payments','Проверка и выплаты',payments,any(i['active'] for i in payments))
    shareholder=route.startswith('motivation_shareholder')
    reports=[link('Основные','motivation_reports',not shareholder and route.startswith(('motivation_report','motivation_plan_summary')))]
    from .shareholder_access import can_view
    if request is not None and can_view(request.user):reports.append(link('Для акционеров','motivation_shareholders',shareholder))
    if admin:reports.append(link('Выгрузка в DWH','loader_motive',route=='loader_motive'))
    group('reports','Отчёты',reports,any(i['active'] for i in reports))
    return groups
