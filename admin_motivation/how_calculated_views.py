"""Full-year plan explanations respect the ordinary report's trusted scope."""
from django.core.exceptions import PermissionDenied,ValidationError
from django.http import Http404,HttpResponseBadRequest
from django.shortcuts import get_object_or_404,render
from django.urls import reverse
from django.views.decorators.http import require_GET
from .models import ShareholderCalculation
from .services.shareholder_access import can_view
from .services.shareholder_scope import scoped_request,query as scoped_query,current
from .services.shareholder_reports import KINDS
from .services import how_calculated
from .services import coefficient_report_store as compact
from .services.shareholder_navigation import navigation


def compact_run(pk):
    # Do not decode the full frozen matrix/configuration on page/detail GET.
    run=get_object_or_404(ShareholderCalculation.objects.only('id','state','as_of','created_at','scenario'),pk=pk,as_of__year=2026)
    from .models import CoefficientReportState
    state=CoefficientReportState.objects.filter(calculation=run,version=compact.VERSION).first()
    run._coefficient_ready=run.state=='completed' and state is not None
    run.configuration=state.configuration if state else {}
    run.metadata={'coefficient_report_version':state.version} if state else {}
    return run


@require_GET
@scoped_request
def report(request,pk):
    if not can_view(request.user):raise PermissionDenied
    run=compact_run(pk)
    mode=request.GET.get('view','coefficients')
    if mode not in ('coefficients','discounts'):raise Http404
    query=request.GET.copy()
    # This report always explains the employee's full saved plan, without
    # invisible product/search filters inherited from an actual-premium page.
    for field in ('period','search','planning','goods','brand'):query.pop(field,None)
    query['year']='2026'
    for field in ('subdivision','author','type','planning','goods','brand'):
        values=[v for v in query.getlist(field) if v]
        query.setlist(field,values)
    if query.get('currency') not in ('USD','RUB'):query['currency']='RUB'
    from .services.report_currency import apply as apply_currency
    currencies=apply_currency(request.user,query)
    query=scoped_query(query)
    kinds=query.getlist('type') or list(KINDS)
    if any(kind not in KINDS for kind in kinds):raise PermissionDenied
    if mode=='discounts':
        from datetime import date,timedelta
        from .models import GlobalCoeffVersion,DiscountSegment
        versions=list(GlobalCoeffVersion.objects.filter(status='approved',effective_from__lte=date(2026,12,31)).order_by('effective_from','pk'))
        periods=[]
        for index,version in enumerate(versions):
            end=versions[index+1].effective_from-timedelta(days=1) if index+1<len(versions) else date(2026,12,31)
            if end<date(2026,1,1):continue
            periods.append({'start':max(version.effective_from,date(2026,1,1)),'end':end,'version':version,
                'rows':[]})
        by_version={period['version'].pk:period for period in periods}
        segments=DiscountSegment.objects.filter(version_id__in=by_version).exclude(o0__isnull=True,o1__isnull=True,o2__isnull=True,o3__isnull=True,o4__isnull=True).order_by('pk').values('version_id','type_discount','o0','o1','o2','o3','o4')
        for segment in segments:
            version_id=segment.pop('version_id');by_version[version_id]['rows'].append(segment)
        target=query.copy();target['view']='coefficients'
        return render(request,'admin_motivation/how_discount_segments.html',{
            'navigation':navigation(request.user,run,'coefficients',query),
            'periods':periods,'people':[],'mode':mode,'coefficients_url':'?'+target.urlencode(),
            'reports_url':reverse('motivation_reports')+'?year=2026','skip_motivation_workflow':True})
    fields=('subdivision','type','author')
    # Cross-report navigation may carry multiselects. Rights were already
    # validated above; leave ambiguous selectors empty rather than fail.
    for field in fields:
        if len(query.getlist(field))>1:query.pop(field,None)
    ready=all(len(query.getlist(field))==1 and query.get(field) and request.GET.get(field) for field in fields)
    scope=current.get();available_kinds=[kind for kind in KINDS if scope is None or kind in scope.kinds]
    employee_links=compact.employee_links(run,available_kinds)
    choices={'subdivision':sorted(employee_links),'author':employee_links.get(query.get('subdivision'),{}).get(query.get('type'),[])}
    if not query.get('type'):
        choices['author']=sorted({author for authors in employee_links.get(query.get('subdivision'),{}).values() for author in authors})
    try:people=how_calculated.selected_report(run,query,kinds) if ready and run.state=='completed' else []
    except ValidationError as error:return HttpResponseBadRequest(' '.join(error.messages))
    from django.core.paginator import Paginator
    page=Paginator(people,10).get_page(1)
    links={}
    for tab in ('coefficients','discounts'):
        target=query.copy();target['view']=tab;links[tab]='?'+target.urlencode()
    target=query.copy();target['view']=mode;target.pop('page',None)
    selected={field:query.getlist(field)[0] if len(query.getlist(field))==1 else '' for field in ('subdivision','author','type')}
    return render(request,'admin_motivation/how_calculated.html',dict(compact_available=compact.ready(run),navigation=navigation(request.user,run,'coefficients',query),currencies=currencies,employee_links=employee_links,ready=ready,selected=selected,run=run,people=page.object_list,page=page,page_query=target.urlencode(),mode=mode,query=query,choices=choices,kinds=available_kinds,tab_links=links,
        reports_url=reverse('motivation_reports')+'?year=2026',skip_motivation_workflow=True))


@require_GET
@scoped_request
def guide(request,pk):
    if not can_view(request.user):raise PermissionDenied
    run=get_object_or_404(ShareholderCalculation.objects.only('id'),pk=pk,as_of__year=2026)
    return render(request,'admin_motivation/calculation_guide_2026.html',{
        'run':run,'navigation':navigation(request.user,run,'guide',scoped_query(request.GET)),
        'reports_url':reverse('motivation_reports')+'?year=2026',
        'details_url':reverse('motivation_how_calculated',args=[run.pk]),
        'skip_motivation_workflow':True})


@require_GET
@scoped_request
def coefficient_details(request,pk,summary_id,position):
    if not can_view(request.user):raise PermissionDenied
    run=compact_run(pk)
    if not compact.ready(run):raise Http404
    from .services.report_currency import apply as apply_currency
    currencies=apply_currency(request.user,request.GET.copy())
    summary=get_object_or_404(compact.summaries(run).filter(currency__in=currencies).only('id','subdivision','author','kind','currency'),pk=summary_id)
    from .services.shareholder_scope import permits
    if not permits({'Подразделение':summary.subdivision,'АвторСделки':summary.author},kind=summary.kind,run=run):raise Http404
    from .models import CoefficientReportDetail
    detail=get_object_or_404(CoefficientReportDetail,summary=summary,position=position)
    from .services.report_evidence import consumed
    consumed(CoefficientReportDetail)
    rows=detail.payload
    for row in rows:
        for key in ('plan','premium'):row[key]=compact.number(row.get(key))
        row['rates']=[compact.number(value) for value in row['rates']]
    from django.http import JsonResponse
    from django.template.loader import render_to_string
    return JsonResponse({'html':render_to_string('admin_motivation/_coefficient_details.html',{'details':rows,'currency':summary.currency},request=request)})
