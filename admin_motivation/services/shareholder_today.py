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
    from .today_average_rates import GROUPS
    from .premium_period_overview import PERIODS
    labels = dict(PERIODS)
    plans = {section['kind']: section['data'].get('employee_plans', {}) for section in ledger.get('sections', [])}
    context['today_plan_details'] = []
    for metric in department:
        key = metric['branch'], str(metric.get('year'))
        detail = plans[metric['kind']].get(key, {})
        context['today_plan_details'].append({
            'period': labels.get(period_code(metric['period']), metric['period']) if ledger.get('original_rules') else metric['period'],
            'department': metric, 'employee': detail.get('employee', {}),
            'families': detail.get('families') or [{'label': name} for name in GROUPS],
        })
    from .premium_forecast import enrich as enrich_forecast
    enrich_forecast(display,ledger)
    forecast=display.pop('forecast_100',None)
    forecast_note=display.pop('forecast_100_note','')
    for card in display.get('period_cards',[]):card.pop('forecast_100',None)
    from .today_average_rates import tables
    context['today_average_rates']=tables(ledger)
    context.update(today_forecast=forecast,today_forecast_note=forecast_note,today_goals=goals,today_department=department,today_author=query.getlist('author')[0])


def plan_window(code, original_rules):
    from .shareholder_personal_targets import COVERAGE
    if original_rules:
        return COVERAGE[code]
    return {'2': ('1', '2'), '5': ('4',)}.get(code, (code,))


def employee_plans(rows, code, original_rules):
    """Use quarter inputs only, without adding overlapping execution windows."""
    from collections import defaultdict
    from .report_basis import archive_inputs
    from .today_average_rates import GROUPS, group
    from .reports import ratio
    from .plan_execution import inputs

    window = plan_window(code, original_rules)
    grouped = defaultdict(lambda: defaultdict(list))
    for row in rows:
        if period_code(row['КварталМотивации']) in window:
            key = row['Подразделение'], str(row['Год'])
            grouped[key][group(row.get('ГруппаПлановПродаж'))].append(row)

    def amounts(items):
        if not items:
            return {}
        plan = sum((r['PlanUSD'] for r in items), ZERO) if all(r['PlanUSD'] is not None for r in items) else None
        fact = sum((r['FactUSD'] for r in items), ZERO) if all(r['FactUSD'] is not None for r in items) else None
        if plan is None or fact is None:
            return {'plan': plan, 'fact': fact, 'ratio': None, 'remaining': None}
        plan, fact = inputs(plan, fact)
        return dict(plan=plan, fact=fact, ratio=ratio(fact, plan, True), remaining=max(ZERO, plan-fact))

    result = {}
    for key, families in grouped.items():
        by_family = {name: archive_inputs(families[name])[0] for name in GROUPS}
        all_rows = [item for items in by_family.values() for item in items]
        if {str(item['Code']) for item in all_rows} != set(window):
            continue
        result[key] = dict(employee=amounts(all_rows),
                           families=[dict(label=name, **amounts(items)) for name, items in by_family.items()])
    return result
