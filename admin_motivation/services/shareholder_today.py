"""Presentation of an immutable shareholder ledger; no independent pay formula."""
from decimal import Decimal
from .reports_next import period_code
from .version_thresholds import period_value

ZERO=Decimal(0)


def progress(ratio):
    return min(Decimal(120),max(ZERO,ratio*100))/Decimal('1.2') if ratio is not None else ZERO


def enrich(context,ledger,display,query,run):
    latest={}
    for goal in display.get('goals',[]):
        if all(goal.get(key) in (None,ZERO) for key in ('plan','fact','possible','calculated')):continue
        key=(goal['kind'],goal.get('branch',''))
        if key not in latest or period_code(goal['period'])>period_code(latest[key]['period']):latest[key]=goal
    goals=[]
    for goal in latest.values():
        threshold=goal.get('threshold')
        goals.append({**goal,'heading':'Личный план' if goal.get('personal_plan') else 'План подразделения' if goal.get('global_scope') else 'База мотивации',
            'bar':progress(goal.get('ratio')),'threshold_bar':progress(threshold) if threshold is not None else None})
    department=[];seen=set()
    for section in display.get('product_sections',[]):
        code=max((period_code(p) for p in section['periods']),default='1')
        threshold=period_value(ledger,ledger.get('payout_threshold_year',2026),code)
        for group in section['groups']:
            for execution in group.get('execution_rows',[])[:1]:
                metric=execution.get('total_metrics',{})
                if metric.get('plan') is None and metric.get('fact') is None:continue
                identity=(section['kind'],group['branch'],metric.get('plan'),metric.get('fact'))
                if identity in seen:continue
                seen.add(identity)
                department.append({**metric,'kind':section['kind'],'branch':group['branch'],'threshold':threshold,
                    'first_quarter':code=='1','bar':progress(metric.get('ratio')),'threshold_bar':progress(threshold) if threshold is not None else None})
    from .premium_forecast import enrich as enrich_forecast
    enrich_forecast(display,ledger)
    forecast=display.pop('forecast_100',None)
    forecast_note=display.pop('forecast_100_note','')
    for card in display.get('period_cards',[]):card.pop('forecast_100',None)
    context.update(today_forecast=forecast,today_forecast_note=forecast_note,today_goals=goals,today_department=department,today_author=query.getlist('author')[0])
