"""Persistent coefficient presentation; GET never rebuilds the matrix."""
from copy import deepcopy,copy
from decimal import Decimal
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.urls import reverse
from ..models import CoefficientReportSummary,CoefficientReportDetail,CoefficientReportState,ShareholderCalculation,ShareholderForecastRead
from .plan_premium_forecast import number,minimum_estimate,VERSION as PLAN_VERSION
from .sql_plan_forecast import VERSION as SQL_VERSION
from .how_calculated import format_rows
from .shareholder_reports import KINDS

VERSION='coefficient-report-store-v1'


def ready(run):
    if hasattr(run,'_coefficient_ready'):return run._coefficient_ready
    return run.state=='completed' and run.metadata.get('coefficient_report_version')==VERSION


def summaries(run):
    from .shareholder_scope import current
    rows=CoefficientReportSummary.objects.filter(calculation=run)
    scope=current.get()
    if scope is not None:
        allowed=Q(pk__in=[])
        for kind in scope.kinds:
            rule,branches=scope.worker(kind)
            clause=Q(kind=kind,subdivision__in=branches)
            if not rule.get('all_authors'):clause&=Q(author=rule.get('author'))
            allowed|=clause
        rows=rows.filter(allowed)
    return rows


def employee_links(run,kinds):
    from .shareholder_scope import permits
    links={}
    if not ready(run):return links
    for branch,kind,author in summaries(run).filter(kind__in=kinds).order_by().values_list('subdivision','kind','author').distinct():
        if permits({'Подразделение':branch,'АвторСделки':author},kind=kind,run=run):
            links.setdefault(branch,{}).setdefault(kind,[]).append(author)
    return {branch:{kind:sorted(set(authors)) for kind,authors in groups.items()} for branch,groups in sorted(links.items())}


def hydrate(person):
    person=deepcopy(person)
    fields=('minimum','plan','turnover_percent','quarter','annual','minimum_rate_low','minimum_rate_high')
    for item in [person,*person.get('positions',[])]:
        for field in fields:
            if item.get(field) is not None:item[field]=number(item[field])
        for rate in item.get('rates',[]):
            for field in ('low','high'):
                if rate.get(field) is not None:rate[field]=number(rate[field])
    return person


def read(run,query,kinds):
    if not ready(run):return []
    rows=summaries(run).filter(kind__in=kinds,currency=query.get('currency','USD'))
    for key in ('subdivision','author'):
        if query.getlist(key):rows=rows.filter(**{key+'__in':query.getlist(key)})
    result=[]
    from .shareholder_scope import permits
    for summary in rows.order_by('subdivision','author','kind'):
        if not permits({'Подразделение':summary.subdivision,'АвторСделки':summary.author},kind=summary.kind,run=run):continue
        person=hydrate(summary.payload)
        for index,position in enumerate(person['positions']):
            position['detail_url']=reverse('motivation_coefficient_details',args=[run.pk,summary.pk,index])
        result.append(person)
        if len(result) == 1:
            from .report_evidence import consumed
            consumed(CoefficientReportSummary)
    return result


def _minimum_rows(run,source,kind,currency):
    from .shareholder_regions import enabled,REGIONS
    quarter=number(run.configuration['quarter_share'])/100
    annual=number(run.configuration['year_share'])/100
    fx=Decimal(1) if currency=='USD' else number(run.configuration.get('forecast_usd_rub'))
    materialized=run.metadata.get('forecast_materialized_version')==SQL_VERSION
    result=[]
    for mode,row in source:
        if str(row.get('Квартал')) not in ('1','2','3','4'):continue
        for code in (str(row.get('Квартал')), '5'):
            expected='separate' if run.scenario=='separate' and code in ('1','2','3') else 'combined'
            if kind=='Кураторы' or enabled(run) and row.get('Подразделение') in REGIONS:expected='combined'
            if mode!=expected:continue
            if materialized:
                quarter_value=number(row.get('MinimumQuarter'+currency));annual_value=number(row.get('MinimumAnnual'+currency))
            else:
                values=minimum_estimate(row,quarter,annual,fx)
                quarter_value,annual_value=values['quarter'],values['annual']
            result.append({**row,'kind':kind,'code':code,'quarter':Decimal(0) if code=='5' else quarter_value,'annual':annual_value})
    return result


def build(run,*,metadata=None):
    """Offline/worker only, one indexed source read per employee, atomically published."""
    from .shareholder_runner import serial
    frozen=copy(run)
    frozen.metadata=metadata if metadata is not None else run.metadata
    if frozen.metadata.get('plan_forecast_version')!=PLAN_VERSION:
        raise ValidationError('В расчёте нет сохранённых планов и ставок. Нужен новый основной расчёт.')
    quarter=number(run.configuration['quarter_share'])/100
    annual=number(run.configuration['year_share'])/100
    with transaction.atomic():
        locked=ShareholderCalculation.objects.select_for_update().get(pk=run.pk)
        if locked.state not in ('running','completed'):raise ValidationError('Расчёт не готов для подготовки таблицы коэффициентов.')
        CoefficientReportSummary.objects.filter(calculation=run).delete()
        count=0
        for kind,tag in KINDS.items():
            source=ShareholderForecastRead.objects.filter(calculation=run,dataset='forecast_plan_'+tag)
            identities=list(source.order_by().values_list('subdivision','author').distinct())
            for branch,author in identities:
                # Finish reading before inserts: works without SQL Server MARS,
                # and memory is bounded to one employee's native plan rows.
                native=list(source.filter(subdivision=branch,author=author).order_by('mode','sequence','position').values_list('mode','payload'))
                for currency in ('USD','RUB'):
                    fx=Decimal(1) if currency=='USD' else number(run.configuration.get('forecast_usd_rub'))
                    people=format_rows(_minimum_rows(frozen,native,kind,currency),'coefficients',quarter,annual,fx)
                    for person in people:
                        details=[position.pop('details') for position in person['positions']]
                        summary=CoefficientReportSummary.objects.create(calculation=run,subdivision=person['branch'],author=person['author'],kind=kind,currency=currency,payload=serial(person))
                        CoefficientReportDetail.objects.bulk_create([CoefficientReportDetail(summary=summary,position=index,payload=serial(values)) for index,values in enumerate(details)],batch_size=500)
                        count+=1
        CoefficientReportState.objects.update_or_create(calculation=run,defaults={'version':VERSION,'configuration':serial({**{key:run.configuration.get(key) for key in ('quarter_share','year_share','forecast_usd_rub')},**({'individual_rules':run.configuration['individual_rules']} if run.configuration.get('individual_rules') else {})})})
        published={**locked.metadata,'coefficient_report_version':VERSION}
        if metadata is None:
            locked.metadata=published;locked.save(update_fields=['metadata'])
            run.metadata=published
    return count
