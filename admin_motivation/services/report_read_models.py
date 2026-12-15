"""Indexed SQL read tables, built with the immutable calculation publication."""
from datetime import date
from django.db.models import Q
from .. import models

VERSION='report-read-models-v1'
FIELDS={'subdivision':'Подразделение','author':'АвторСделки','planning':'ГруппаПлановПродаж','goods':'ГруппаТоваров','brand':'Марка','channel':'Канал','partner':'Партнер'}


def model_for(dataset):
    if dataset.startswith('period_'):return models.ShareholderPeriodRead
    for prefix,name in [('report_','Premium'),('forecast_plan_','Forecast'),('partners_','Partner'),('deals_','Deal'),('annual_','Annual'),('eligibility_','Annual'),('perf_','Execution'),('dept_','Execution'),('basis_','Execution'),('execution_','Execution')]:
        if dataset.startswith(prefix):return getattr(models,'Shareholder'+name+'Read')
    return None


def ready(run):return run.state=='completed' and run.metadata.get('report_read_models_version')==VERSION


def write(chunk, *, enriched=False, run=None):
    model=model_for(chunk.dataset)
    if model is None:return
    from .reports_next import period_code
    from . import snapshot_insert
    projected=[]
    from .report_metrics import project
    for position,row in enumerate(chunk.payload):
        values={key:row.get(field) for key,field in FIELDS.items()}
        if values['author'] is None:values['author']=row.get('ScopeAuthor')
        code=str(row.get('Code') or row.get('code') or '')
        if not code:code=period_code(row.get('КварталМотивации') or row.get('period') or '')
        if chunk.dataset.startswith(('annual_','forecast_plan_')):code=str(row.get('Квартал') or '')
        closed=row.get('ДатаЗакрытияСделки')
        try:closed=date.fromisoformat(str(closed)[:10]) if closed else None
        except ValueError:closed=None
        projected.append(dict(position=position,period=code,closed_date=closed,
                              **values,**project(chunk.dataset, row)))
    if not projected:
        return
    if snapshot_insert.supported(run or chunk):
        snapshot_insert.insert(model, chunk, projected, enriched)
        return
    objects = [model(calculation_id=chunk.calculation_id,chunk=chunk,mode=chunk.mode,
                     sequence=chunk.sequence,dataset=chunk.dataset,payload=row,**values)
               for row,values in zip(chunk.payload,projected)]
    model.objects.bulk_create(objects,batch_size=500)


def queryset(run,dataset,query=None,*,author=True,products=True,periods=None,start=None,end=None):
    model=model_for(dataset)
    if model is None:return None
    from .shareholder_scope import current,TAGS,_basis
    scope=current.get();kind=TAGS.get(dataset.rsplit('_',1)[-1])
    rows=model.objects.filter(calculation_id=run.pk,dataset=dataset)
    if dataset.startswith('deals_'):
        months=[month for quarter in run.quarters for month in range((int(quarter)-1)*3+1,int(quarter)*3+1)]
        rows=rows.filter(closed_date__lte=run.as_of,closed_date__year=2026,closed_date__month__in=months)
    if scope is not None and kind:
        if kind not in scope.kinds:return rows.none()
        rule,branches=scope.worker(kind)
        rows=rows.filter(subdivision__in=branches)
        if not _basis.get() and not dataset.startswith('dept_') and not rule.get('all_authors'):
            permitted=Q(author=rule.get('author'))
            if dataset.startswith('perf_'):permitted|=Q(author__isnull=True)|Q(author='')
            rows=rows.filter(permitted)
    if run.scenario=='combined' or dataset.endswith('_cur'):rows=rows.filter(mode='combined')
    if query is not None:
        for key in FIELDS:
            if key=='author' and not author or key in ('planning','goods','brand') and not products:continue
            values=query.getlist(key)
            if values:rows=rows.filter(**{key+'__in':values})
    if dataset.startswith('deals_') and query is not None and query.get('_partner_rows')=='1':
        partner=query.get('_partner','')
        rows=rows.filter(Q(partner=partner) if partner else Q(partner='')|Q(partner__isnull=True))
    if periods is not None:rows=rows.filter(period__in=periods)
    if start:rows=rows.filter(closed_date__gte=start)
    if end:rows=rows.filter(closed_date__lte=end)
    return rows


def records(run,dataset,query=None,**options):
    rows=queryset(run,dataset,query,**options)
    if rows is None:return
    from .report_evidence import consumed
    first = not dataset.startswith('eligibility_')
    # No archive chunk JSON or another employee's payload is deserialized.
    for mode,payload in rows.order_by('mode','sequence','position').values_list('mode','payload').iterator(chunk_size=500):
        if first:
            consumed(rows.model)
            first = False
        yield mode,payload


def dimensions(run,dataset,fields,*,report_periods=False):
    """SQL DISTINCT facets without loading JSON, under the same trusted scope."""
    from .shareholder_scope import permits
    rows=queryset(run,dataset)
    if report_periods:
        rows=rows.filter(period__in=[*map(str,run.quarters),'5'])
        if run.scenario=='separate' and not dataset.endswith('_cur'):
            from .shareholder_regions import enabled,REGIONS
            modes=Q(mode='separate',period__in=['1','2','3'])|Q(mode='combined',period__in=['4','5'])
            if enabled(run):modes=(modes & ~Q(subdivision__in=REGIONS))|Q(mode='combined',subdivision__in=REGIONS)
            rows=rows.filter(modes)
    columns=list(dict.fromkeys(['subdivision','author',*fields]))
    for item in rows.order_by().values(*columns).distinct().iterator(chunk_size=500):
        row={FIELDS[key]:value for key,value in item.items()}
        if permits(row,dataset,run=run):yield row


def rebuild(run):
    """Offline only: publish all indexes atomically, without DWH or payout changes."""
    from django.db import transaction
    from django.core.exceptions import ValidationError
    from .report_basis import archive_inputs
    from .shareholder_runner import serial
    with transaction.atomic():
        run=models.ShareholderCalculation.objects.select_for_update().get(pk=run.pk)
        if run.state!='completed':raise ValidationError('Индексировать можно только завершённый расчёт.')
        run.chunks.filter(dataset__startswith='basis_').delete()
        run.chunks.filter(dataset__startswith='execution_').delete()
        for prefix in ('Premium','Forecast','Partner','Deal','Execution','Annual'):
            getattr(models,'Shareholder'+prefix+'Read').objects.filter(calculation=run).delete()
        from . import published_periods
        prepare = published_periods.supported(run)
        groups={};count=0
        # Keep SQL Server cursors closed between reading and writing batches.
        def archive():
            last = 0
            while True:
                batch = list(run.chunks.filter(pk__gt=last).order_by('pk')[:16])
                if not batch:
                    break
                yield from batch
                last = batch[-1].pk
        run._read_counts = {}
        for chunk in archive():
            if not (prepare and chunk.dataset.startswith('report_')):
                write(chunk, run=run)
            if model_for(chunk.dataset) and chunk.payload:
                run._read_counts[chunk.dataset] = run._read_counts.get(chunk.dataset,0)+len(chunk.payload)
                count+=len(chunk.payload)
            if chunk.dataset.startswith('report_'):
                groups.setdefault((chunk.mode,chunk.dataset.rsplit('_',1)[-1]),[]).extend(chunk.payload)
        for (mode,tag),rows in groups.items():
            inputs,execution=archive_inputs(rows)
            for dataset,values in [('basis_'+tag,inputs),('execution_'+tag,execution)]:
                chunk=models.ShareholderSnapshot.objects.create(calculation=run,mode=mode,dataset=dataset,sequence=0,payload=serial(values))
                write(chunk, run=run)
                if values:
                    run._read_counts[dataset] = run._read_counts.get(dataset,0)+len(values)
        groups.clear()
        from .report_metrics import VERSION as METRICS_VERSION
        run.metadata={**run.metadata,'report_read_models_version':VERSION,'report_metrics_version':METRICS_VERSION}
        if prepare:
            run.metadata.update(published_periods.publish(run,run.metadata))
        else:
            run.metadata.pop('period_facts_version',None)
            run.metadata.pop('period_facts_counts',None)
            run.metadata.pop('period_product_fallback',None)
            run.metadata.pop('verified_read_counts',None)
            models.ShareholderPeriodRead.objects.filter(calculation=run).delete()
        run.save(update_fields=['metadata'])
    return count
