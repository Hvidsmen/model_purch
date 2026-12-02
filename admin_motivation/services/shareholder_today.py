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
    selected=set(query.getlist('period')) or {*map(str,run.quarters),'5'}
    buttons=[]
    for q in sorted(run.quarters):
        codes=[str(v) for v in sorted(run.quarters) if v<=q]
        target=query.copy();target.pop('export',None);target.pop('page',None);target.setlist('period',codes)
        roman=('I','II','III','IV')
        label=roman[q-1]+' квартал' if len(codes)==1 else ('I–'+roman[q-1] if codes==list(map(str,range(1,q+1))) else ', '.join(roman[int(v)-1] for v in codes))+' кварталы'
        buttons.append({'label':label, 'url':'?'+target.urlencode(),'active':selected==set(codes)})
    target=query.copy();target.pop('export',None);target.pop('page',None);codes=[*map(str,sorted(run.quarters)),'5'];target.setlist('period',codes)
    buttons.append({'label':'Год','url':'?'+target.urlencode(),'active':selected==set(codes)})
    from .premium_forecast import enrich as enrich_forecast
    enrich_forecast(display,ledger)
    forecast=display.pop('forecast_100',None)
    forecast_note=display.pop('forecast_100_note','')
    for card in display.get('period_cards',[]):card.pop('forecast_100',None)
    context.update(today_forecast=forecast,today_forecast_note=forecast_note,today_goals=goals,today_department=department,today_period_buttons=buttons,today_author=query.getlist('author')[0])
