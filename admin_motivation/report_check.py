"""One bounded report per POST. Only table names and diagnostics leave the server."""
from copy import copy
from time import perf_counter
from django.core.exceptions import PermissionDenied
from django.db import connection
from django.db.models import Count
from django.http import JsonResponse, QueryDict
from django.urls import resolve, reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST
from . import models
from .services import coefficient_report_store, report_metrics, report_read_models, published_periods
from .services.report_evidence import observe
from .services.shareholder_access import can_start
from .services.shareholder_reports import TITLES, KINDS

TABLES = {name: getattr(models, 'Shareholder'+name+'Read')
          for name in ('Premium','Forecast','Execution','Annual','Partner','Deal')}
TABLES.update(CoefficientSummary=models.CoefficientReportSummary,
              CoefficientDetail=models.CoefficientReportDetail)
STEPS = {**TITLES, 'partners':'По партнёрам', 'coefficients':'Коэффициенты и сегменты',
         'position':'Детализация коэффициента'}
TAGS = {v:k for k,v in KINDS.items()}


def catalog_runs():
    return models.ShareholderCalculation.objects.filter(
        state='completed', is_archived=False, as_of__year=2026).order_by('-created_at','-pk')


def inventory(run):
    result = {}
    if published_periods.ready(run):
        result['Period'] = {'rows':models.ShareholderPeriodRead.objects.filter(calculation=run).count()}
    for key, model in TABLES.items():
        rows = (model.objects.filter(summary__calculation=run) if key == 'CoefficientDetail'
                else model.objects.filter(calculation=run))
        if key == 'Annual':
            rows = rows.filter(dataset__startswith='annual_')
        counts = {'rows':Count('pk')}
        if hasattr(model, 'metrics_ready'):
            counts['prepared'] = Count('metrics_ready')
        result[key] = rows.aggregate(**counts)
    state = models.CoefficientReportState.objects.filter(calculation=run,version=coefficient_report_store.VERSION).exists()
    return dict(database=connection.vendor, scenario=run.scenario, run=str(run.pk), date=run.as_of,
                periods=published_periods.ready(run), indexed=report_read_models.ready(run), metrics=report_metrics.active(run),
                coefficients=state, tables=result, steps=STEPS)


def sample(run, step):
    if step == 'position':
        detail = models.CoefficientReportDetail.objects.filter(summary__calculation=run).values_list('summary_id','position').first()
        if detail:
            return 'motivation_coefficient_details', [run.pk, *detail], {}
        return
    if step == 'coefficients':
        identity = run.coefficient_summaries.values('subdivision','author','kind','currency').first()
        if identity:
            identity['type'] = identity.pop('kind')
            return 'motivation_how_calculated', [run.pk], identity
        return
    table = {'deals':'Deal','partners':'Partner','registry':'Annual','team':'Forecast'}.get(step,'Premium')
    prefix = {'Deal':'deals_', 'Partner':'partners_', 'Annual':'annual_', 'Forecast':'forecast_plan_', 'Premium':'report_'}[table]
    rows = TABLES[table].objects.filter(calculation=run, dataset__in=[prefix+t for t in TAGS],
                                      mode='combined').exclude(subdivision=None).exclude(subdivision='')
    if step != 'deals':
        rows = rows.exclude(author=None).exclude(author='')
    item = rows.values('dataset','subdivision','author','period','closed_date').first()
    if not item:
        if table in ('Annual','Forecast'):
            fallback = sample(run,'mine')
            if fallback:
                return fallback[0], [run.pk, step], fallback[2]
        return
    values = {'type':TAGS[item['dataset'].rsplit('_',1)[1]], 'subdivision':item['subdivision'], 'currency':'RUB'}
    if item['author']:
        values['author'] = item['author']
    if step=='deals':
        values['run'] = '1'
        if item['closed_date']:
            values['start'] = values['end'] = item['closed_date'].isoformat()
    elif step=='partners':
        values['product_view'] = 'partners'
        values['period'] = item['period']
    return 'motivation_shareholder_report', [run.pk, 'today' if step=='partners' else step], values


def probe(request, run, step):
    # Exclude inventory and sample queries from evidence of actual report use.
    target = sample(run,step)
    if not target:
        return {'error':'Нет строки для контрольного отбора'}
    name, args, values = target
    req = copy(request)
    req.method = 'GET'
    req.GET = QueryDict('',mutable=True)
    req.GET.update(values)
    req.POST = QueryDict('')
    req.path = req.path_info = reverse(name,args=args)
    req.META = dict(request.META,REQUEST_METHOD='GET',PATH_INFO=req.path,QUERY_STRING=req.GET.urlencode())
    match = req.resolver_match = resolve(req.path_info)
    names = {model._meta.db_table:key for key,model in TABLES.items()}
    names[models.ShareholderPeriodRead._meta.db_table] = 'Period'
    archive = models.ShareholderSnapshot._meta.db_table
    start = perf_counter()
    with observe([*names,archive]) as evidence:
        response = match.func(req,*match.args,**match.kwargs)
    if response.status_code != 200:
        return {'error':f'HTTP {response.status_code}'}
    used = evidence['used'] & evidence['read']
    return dict(used=sorted(names[t] for t in used if t in names),
                summed=sorted(names[t] for t in used & evidence['aggregated'] & evidence['summed'] if t in names),
                archive=archive in evidence['read'], ms=round((perf_counter()-start)*1000))


@never_cache
@require_POST
def check(request,pk):
    if not can_start(request.user):
        raise PermissionDenied
    run = catalog_runs().only("id", "state", "metadata", "scenario", "as_of").first()
    if not run or run.pk != pk:
        return JsonResponse({'error':'Расчёт сменился. Обновите каталог.'},status=409)
    step = request.POST.get('step')
    if step not in STEPS and step != 'inventory':
        return JsonResponse({'error':'Неизвестный отчёт'},status=400)
    try:
        return JsonResponse(inventory(run) if step=='inventory' else probe(request,run,step))
    except Exception as exc:
        # Never return SQL, parameters or reports with employee details.
        return JsonResponse({'error':'Проверка не выполнена ('+type(exc).__name__+')'},status=500)
