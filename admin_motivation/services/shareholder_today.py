"""Presentation of an immutable shareholder ledger; no independent pay formula."""
from decimal import Decimal
from .reports_next import period_code
from .minimum_plan_premium import lookup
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
    minimum = lookup(ledger)
    config = getattr(run, 'configuration', {}) or {}
    for goal in latest.values():
        code = period_code(goal['period'])
        # The progress card represents one period, even with multiple tabs selected.
        amount = minimum(row for row in ledger['rows']
                         if row['code'] == code and row['kind'] == goal['kind']
                         and (not goal.get('branch') or row['subdivision'] == goal['branch']))
        share = config.get('year_share' if code == '5' else 'quarter_share')
        threshold=goal.get('threshold')
        plan = goal.get('plan')
        threshold_amount = (plan * threshold if not goal.get('first_quarter') and
                            plan is not None and plan > 0 and threshold is not None else None)
        goals.append({**goal, 'period_minimum': amount, 'minimum_share': share, 'annual_minimum': code == '5',
            'threshold_amount':threshold_amount,'heading':'Личный план' if goal.get('personal_plan') else 'План подразделения' if goal.get('global_scope') else 'База мотивации',
            'bar':progress(goal.get('ratio')),'threshold_bar':progress(threshold) if threshold is not None else None})
    # Use the complete branch/type basis, not the general department base
    # or the selected employee's personal share.
    latest_bases={}
    selected_codes={column['code'] for column in display['period_columns']} if 'period_columns' in display else {'1','2','3','4','5'}
    for section in ledger.get('sections',[]):
        for metric in section.get('data',{}).get('coefficient_performance',[]):
            code=period_code(metric.get('period'))
            if code not in selected_codes:continue
            key=(section['kind'],metric['subdivision'],metric.get('year'))
            if key not in latest_bases or code>latest_bases[key][0]:latest_bases[key]=(code,metric)
    department=[]
    for (kind,branch,year),(code,metric) in latest_bases.items():
        threshold=period_value(ledger,year or ledger.get('payout_threshold_year',2026),code)
        department.append({**metric,'kind':kind,'branch':branch,'threshold':threshold,
            'first_quarter':code=='1','bar':progress(metric.get('ratio')),
            'threshold_bar':progress(threshold) if threshold is not None else None})
    from .premium_forecast import enrich as enrich_forecast
    enrich_forecast(display,ledger)
    forecast=display.pop('forecast_100',None)
    forecast_note=display.pop('forecast_100_note','')
    for card in display.get('period_cards',[]):card.pop('forecast_100',None)
    from .today_average_rates import tables
    context['today_average_rates']=tables(ledger)
    context.update(today_forecast=forecast,today_forecast_note=forecast_note,today_goals=goals,today_department=department,today_author=query.getlist('author')[0])
