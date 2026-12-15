"""Frozen main snapshots and the distinct Moscow-2026 payout source."""
from copy import deepcopy
from datetime import date
from calendar import monthrange
from decimal import Decimal,ROUND_HALF_UP
from types import SimpleNamespace
from uuid import uuid4
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import QueryDict
from django.utils import timezone


def main_source(year, period):
    """Use one run for the whole grid. Partial results are preview-only."""
    from ..models import ShareholderCalculation
    month = 12 if period == 5 else period * 3
    end = date(year, month, monthrange(year, month)[1])
    runs = ShareholderCalculation.objects.filter(
        main_job__isnull=False, state='completed', is_archived=False, as_of__year=year,
    ).order_by('-completed_at', '-created_at', '-pk')
    def includes_period(run):
        return {1, 2, 3, 4}.issubset(run.quarters) if period == 5 else period in run.quarters

    for run in runs.filter(as_of__gte=end).defer('configuration').iterator(chunk_size=8):
        if includes_period(run) and run.metadata.get('manager_correction_mode') == 'period-unified-v1':
            return run, True
    previews = runs.only('pk', 'as_of', 'quarters').iterator(chunk_size=8)
    return next((run for run in previews if includes_period(run)), None), False


def moscow(branch, names=None):
    from .subdivision_aliases import canonical,mapping
    target=canonical(branch.subdivision_key,mapping() if names is None else names)
    return target=='Д-Москва' or branch.subdivision_name=='Д-Москва'


def main_execution(run):
    return SimpleNamespace(pk=run.pk,run_id=run.pk,completed_at=run.completed_at,source_snapshot=run,state=run.state,parameters={'fact_year':run.as_of.year,
        'fao_reviews':run.configuration.get('fao_reviews',{}),
        'premium_amount_quarters':run.quarters,
        'calculation_subdivisions':run.metadata.get('branches',['Д-Москва','ТЕРМОТРЕЙД'])})


def execution_for(batch):
    return main_execution(batch.shareholder_calculation) if batch.shareholder_calculation_id else batch.execution


def label(batch):
    return 'Основной расчёт' if batch.shareholder_calculation_id else 'Д-Москва 2026'


def funds(run,branch,period,currency):
    from .shareholder_reports import data_for
    from .shareholder_scope import current
    query=QueryDict(mutable=True)
    query['currency']=currency;query.setlist('period',[str(period)]);query.setlist('subdivision',[branch.subdivision_key]);query.setlist('type',['Продажи','Политики','Директора'])
    # Allocation authorization is branch-based, not the current report reader's author filter.
    token=current.set(None)
    try:ledger=data_for(run,query,detailed=False,include_forecast=False)
    finally:current.reset(token)
    from .premium_distribution import KINDS
    rows=[];result=[]
    for kind in KINDS:
        for payment,field in ([('annual','amount'),('catchup','bonus')] if period==5 else [('quarter','amount')]):
            subtotal=Decimal(0)
            for row in ledger['rows']:
                if row['kind']!=kind:continue
                amount=Decimal(str(row[field])).quantize(Decimal('.01'),rounding=ROUND_HALF_UP)
                subtotal+=amount
                rows.append(dict(id=uuid4().hex,kind=kind,payment=payment,author='' if row.get('unallocated') else row['author'],original=str(amount),amount=str(amount),comment=''))
            result.append(dict(kind=kind,payment=payment,amount=str(subtotal)))
    if not rows:raise ValidationError('В выбранном срезе нет начислений этого подразделения за период.')
    return result,rows


def main_baseline(run,period,currency):
    """CEO preview reads the same frozen amounts later used for allocation."""
    from .shareholder_reports import data_for
    from .shareholder_scope import current
    from .closing_coefficient import without_correction
    query=QueryDict(mutable=True);query['currency']=currency;query.setlist('period',[str(period)]);query.setlist('type',['Продажи','Политики','Директора'])
    scope=current.set(None);correction=without_correction.set(True)
    try:ledger=data_for(run,query,detailed=False,include_forecast=False)
    finally:without_correction.reset(correction);current.reset(scope)
    rows=[]
    for row in ledger['rows']:
        if run.as_of.year==2026 and row['subdivision'] in ('Д-Москва','ТЕРМОТРЕЙД'):continue
        for payment,field in ([('annual','amount'),('catchup','bonus')] if period==5 else [('quarter','amount')]):
            rows.append(dict(branch=row['subdivision'],kind=row['kind'],author=row['author'],payment=payment,before=str(row[field])))
    return rows


@transaction.atomic
def create(user,run,branch,period,currency):
    from ..models import PremiumDistribution,Subdivision,PeriodMotivationCoefficient
    from .premium_distribution import authorize,event
    authorize(user,branch,write=True)
    if run.state!='completed' or run.is_archived:raise ValidationError('Выберите завершённый действующий основной расчёт.')
    if run.metadata.get('manager_correction_mode')!='period-unified-v1':raise ValidationError('Создайте новый основной срез: прежний запуск содержит встроенные корректировки гендиректора.')
    year=run.as_of.year
    if year==2026 and moscow(branch):raise ValidationError('Для Д-Москвы за 2026 год выплата производится только по расчёту «Д-Москва 2026».')
    if period not in (*run.quarters,5) or currency not in ('USD','RUB'):raise ValidationError('Недоступный период или валюта.')
    month=12 if period==5 else period*3
    if date(year,month,monthrange(year,month)[1])>=timezone.localdate():raise ValidationError('Период ещё не закрыт.')
    if run.as_of<date(year,month,monthrange(year,month)[1]):raise ValidationError('Срез не охватывает весь период выплаты.')
    Subdivision.all_objects.select_for_update().get(pk=branch.pk)
    if PremiumDistribution.objects.filter(subdivision=branch,year=year,period=period,state__in=['draft','completed']).exists():raise ValidationError('Распределение за этот период уже создано. Двойная выплата из другого источника запрещена.')
    from .fao_review import ensure_ready
    ensure_ready(branch,year,period,main_execution(run))
    record=PeriodMotivationCoefficient.objects.select_for_update().filter(subdivision=branch,year=year,period=period).first()
    from .closing_return import pending,attach_previous
    if not record or pending(record):raise ValidationError('Гендиректор должен подтвердить коэффициенты этого периода.')
    current_funds,rows=funds(run,branch,period,currency)
    other='RUB' if currency=='USD' else 'USD';other_funds,other_rows=funds(run,branch,period,other)
    from .distribution_shared import POLICY
    source={'source_family':'main','run_id':str(run.pk),'source_title':run.name,'source_as_of':str(run.as_of),
        'parameters':main_execution(run).parameters,'export_snapshot':run.configuration,
        'funds_by_currency':{currency:current_funds,other:other_funds},
        'workflow':{'stage':'kpi','rebalance_policy':POLICY,'coefficient':str(record.coefficient),'kind_coefficients':record.kind_coefficients,
            'personal_coefficients':record.personal_coefficients,'coefficient_revision':record.revision,'confirmed_by':record.confirmed_by_id,'confirmed_at':record.confirmed_at.isoformat()},
        'director_kpi_base':{'funds':deepcopy(current_funds),'rows':deepcopy(rows),'other_currency':other,'other_funds':deepcopy(other_funds),'other_rows':deepcopy(other_rows)}}
    batch=PremiumDistribution.objects.create(shareholder_calculation=run,subdivision=branch,year=year,period=period,currency=currency,funds=current_funds,rows=rows,source=source,created_by=user)
    attach_previous(batch,record);batch.save();event(batch,user,'created')
    return batch
