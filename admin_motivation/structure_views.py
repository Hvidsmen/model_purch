"""Main calculation/report entry points; legacy Moscow URLs remain stable."""
from copy import deepcopy
from types import SimpleNamespace
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import render,get_object_or_404,redirect
from django.urls import reverse
from django.views.decorators.http import require_GET,require_http_methods
from .models import ShareholderCalculation,StaffPlanCalculation
from .services.shareholder_access import can_view,can_start
from base.access import can_access
from .services.shareholder_scope import scoped_request,current,report_kinds


def selected_run(runs,value,uuid=False):
    if not value:return runs.first()
    try:
        if uuid:
            from uuid import UUID
            value=UUID(value)
        else:value=int(value)
    except (ValueError,TypeError,AttributeError):raise Http404('Некорректный расчёт.')
    return get_object_or_404(runs,pk=value)


def year(request):
    value=request.GET.get('year','2026')
    if value not in ('2026','2027'):raise Http404('Доступны 2026 и 2027 годы.')
    return int(value)


@require_GET
@scoped_request
def reports(request):
    selected=year(request)
    if not can_view(request.user):
        if not can_access(request.user,'motivation_editor'):raise PermissionDenied
        if 'year' not in request.GET:return redirect(reverse('motivation_reports')+'?year=2027')
        if selected!=2027:raise PermissionDenied
    if selected==2026:
        runs=ShareholderCalculation.objects.filter(state='completed',is_archived=False,as_of__year=2026).order_by('-created_at','-pk')
        run=selected_run(runs,request.GET.get('snapshot'),uuid=True)
        from .services.shareholder_reports import TITLES
        cards=[{'title':TITLES[k],'url':reverse('motivation_shareholder_report',args=[run.pk,k])} for k in TITLES if k in report_kinds(request.user)] if run else []
    else:
        runs=StaffPlanCalculation.objects.select_related('plan','version').order_by('-created_at','-pk')
        run=selected_run(runs,request.GET.get('snapshot'))
        cards=[{'title':'Плановая премия сотрудников · 100% плана','url':reverse('motivation_main_plan_report',args=[run.pk])}] if run else []
    return render(request,'admin_motivation/main_reports.html',{'year':selected,'runs':runs[:50],'run':run,'cards':cards,'skip_motivation_workflow':True,'can_calculate':can_start(request.user)})


@require_http_methods(['GET','POST'])
def calculations(request):
    selected=year(request)
    if not can_view(request.user):
        if not can_access(request.user,'motivation_editor'):raise PermissionDenied
        if 'year' not in request.GET:return redirect(reverse('motivation_main_calculations')+'?year=2027')
        if selected!=2027:raise PermissionDenied
    if selected==2026:
        # Preserve the read-only snapshot entry for report roles, without exposing
        # operational settings or scheduling privileges.
        from base.access import role_for, FINANCIER, MOTIVATION_VIEWER
        if not can_start(request.user) and role_for(request.user,'motivation') not in (FINANCIER,MOTIVATION_VIEWER):
            from .shareholder_views import index
            return index(request)
        from .operation_views import calculations as center
        return center(request)
    from .staff_plan_views import page
    return page(request)


@require_GET
def moscow_reports(request):
    from .reports_next_views import index
    return index(request)


@require_GET
@scoped_request
def plan_report(request,pk):
    if not can_view(request.user) and not can_access(request.user,'motivation_editor'):raise PermissionDenied
    run=get_object_or_404(StaffPlanCalculation.objects.select_related('plan','version'),pk=pk)
    result=deepcopy(run.result)
    scope=current.get()
    if scope:
        def permits(row):
            return scope.permits({'ТипКоэф':row['kind'],'Подразделение':row.get('display_subdivision',row['subdivision']),'АвторСделки':row['name']})
        result['rows']=[r for r in result['rows'] if permits(r)]
        identities={(r['kind'],r['subdivision'],r['name']) for r in result['rows']}
        result['details']=[r for r in result.get('details',[]) if (r['kind'],r['subdivision'],r['name']) in identities]
        result['warnings']=[]
    from decimal import Decimal
    total=sum((Decimal(r['total']) for r in result['rows']),Decimal(0))
    if request.GET.get('excel'):
        from .staff_plan_views import excel
        return excel(SimpleNamespace(pk=run.pk,inputs=run.inputs,result=result))
    return render(request,'admin_motivation/main_plan_report.html',{'run':run,'rows':result['rows'],'total':total,'warnings':result.get('warnings',[]),'skip_motivation_workflow':True})
