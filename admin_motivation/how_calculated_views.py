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


@require_GET
@scoped_request
def report(request,pk):
    if not can_view(request.user):raise PermissionDenied
    run=get_object_or_404(ShareholderCalculation,pk=pk,as_of__year=2026)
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
    query=scoped_query(query)
    kinds=query.getlist('type') or list(KINDS)
    if any(kind not in KINDS for kind in kinds):raise PermissionDenied
    # Build choices only from already-authorized frozen rows, including planned
    # employees who have no actual premium rows yet.
    blank=query.copy()
    for field in ('subdivision','author','type','planning','goods','brand'):blank.pop(field,None)
    blank=scoped_query(blank)
    from .services.plan_premium_forecast import load_minimum
    allowed=load_minimum(run,blank,how_calculated.PERIODS,blank.getlist('type') or list(KINDS)) if run.state=='completed' else []
    choices={field:sorted({str(row.get(column) or '') for row in allowed if row.get(column)}) for field,column in [('subdivision','Подразделение'),('author','АвторСделки')]}
    scope=current.get();available_kinds=[kind for kind in KINDS if scope is None or kind in scope.kinds]
    try:people=how_calculated.report(run,query,mode,kinds) if run.state=='completed' else []
    except ValidationError as error:return HttpResponseBadRequest(' '.join(error.messages))
    links={}
    for tab in ('coefficients','discounts'):
        target=query.copy();target['view']=tab;links[tab]='?'+target.urlencode()
    from django.core.paginator import Paginator
    page=Paginator(people,10).get_page(request.GET.get('page'))
    target=query.copy();target['view']=mode;target.pop('page',None)
    selected={field:query.getlist(field)[0] if len(query.getlist(field))==1 else '' for field in ('subdivision','author','type')}
    return render(request,'admin_motivation/how_calculated.html',dict(selected=selected,run=run,people=page.object_list,page=page,page_query=target.urlencode(),mode=mode,query=query,choices=choices,kinds=available_kinds,tab_links=links,
        reports_url=reverse('motivation_reports')+'?year=2026',skip_motivation_workflow=True))


@require_GET
@scoped_request
def guide(request,pk):
    if not can_view(request.user):raise PermissionDenied
    run=get_object_or_404(ShareholderCalculation,pk=pk,as_of__year=2026)
    from .services.shareholder_regions import GATE_VERSION,gate_version
    return render(request,'admin_motivation/calculation_guide_2026.html',{
        'run':run,'policy_three_gates':gate_version(run)==GATE_VERSION,
        'reports_url':reverse('motivation_reports')+'?year=2026',
        'details_url':reverse('motivation_how_calculated',args=[run.pk]),
        'skip_motivation_workflow':True})
