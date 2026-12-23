"""Presentation of an immutable shareholder ledger; no independent pay formula."""
from decimal import Decimal, ROUND_HALF_UP
from .reports_next import period_code
from .minimum_plan_premium import lookup
from .version_thresholds import PLAN_REFERENCE, below_threshold, highlight_low_plan, period_value

ZERO=Decimal(0)


def lifetime_rows(run, amounts, total):
    """Split the saved total at the snapshot quarter, regardless of the active tabs."""
    from .premium_period_overview import default_period

    current = default_period(run)
    names = {'1': 'I', '2': 'II', '3': 'III', '4': 'IV'}
    quarters = [code for code in names if code in amounts and (code <= current or amounts[code])]
    previous = [code for code in quarters if code < current]
    rows = []
    if len(previous) > 1:
        first, last = previous[0], previous[-1]
        if int(last) - int(first) + 1 == len(previous):
            label = f'{names[first]}–{names[last]}'
        else:
            label = ', '.join(names[code] for code in previous)
        rows.append({'label': label + ' кварталы', 'amount': sum(amounts[code] for code in previous)})
        quarters = quarters[len(previous):]
    for code in quarters:
        rows.append({'label': names[code] + ' квартал', 'amount': amounts[code]})
    if '5' in amounts:
        label = 'Годовая часть за I–IV кв.' if current == '4' and names.keys() <= amounts.keys() else 'Годовая часть'
        rows.append({'label': label, 'amount': amounts['5']})
    if amounts.get('catchup'):
        rows.append({'label': 'Доплата за кварталы', 'amount': amounts['catchup']})

    # Keep each payment identical to its own report_cash display.
    def rounded(value):
        return value.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

    for row in rows:
        row['amount'] = rounded(row['amount'])
    difference = rounded(total) - sum((row['amount'] for row in rows), ZERO)
    if difference:
        rows.append({'label': 'Округление', 'amount': difference})
    return rows


def progress(ratio):
    return min(Decimal(120),max(ZERO,ratio*100))/Decimal('1.2') if ratio is not None else ZERO


def _plan_progress(code, ratio, threshold):
    """Q1 uses the 80% reference for colour only, without a payout gate."""
    return {
        'bar': progress(ratio),
        'threshold_bar': progress(threshold) if threshold is not None else None,
        'under_threshold': below_threshold(code, ratio, threshold),
        'highlight_low': highlight_low_plan(code, ratio, threshold),
    }


def family_bonuses(ledger):
    """Use selected employee payments, independently of cumulative plan windows."""
    from .today_average_rates import group
    bonuses = {}
    field = 'PotentialCatchup' + ledger.get('currency', 'RUB')
    for section in ledger.get('sections', []):
        for row in section['data'].get('_source_rows', []):
            value = row.get(field)
            if value is None:
                continue
            key = (section['kind'], row.get('Подразделение'), str(row.get('Год')),
                   period_code(row['КварталМотивации']), group(row.get('ГруппаПлановПродаж')))
            bonuses[key] = bonuses.get(key, ZERO) + Decimal(str(value))
    return bonuses


def enrich(context,ledger,display,query,run):
    selected_codes={column['code'] for column in display['period_columns']} if 'period_columns' in display else {'1','2','3','4','5'}
    goals=[]
    minimum = lookup(ledger)
    config = getattr(run, 'configuration', {}) or {}
    for goal in display.get('goals', []):
        code = period_code(goal['period'])
        if code not in selected_codes or all(goal.get(k) in (None, ZERO) for k in ('plan','fact','possible','calculated')):
            continue
        amount = minimum(row for row in ledger['rows']
                         if row['code'] == code and row['kind'] == goal['kind']
                         and (not goal.get('branch') or row['subdivision'] == goal['branch']))
        share = config.get('year_share' if code == '5' else 'quarter_share')
        threshold=goal.get('threshold')
        plan = goal.get('plan')
        threshold_amount = (plan * threshold if not goal.get('first_quarter') and
                            plan is not None and plan > 0 and threshold is not None else None)
        goals.append({**goal, 'period_minimum': amount, 'minimum_share': share, 'annual_minimum': code == '5',
            'plan_80': plan * PLAN_REFERENCE if plan is not None else None,
            'threshold_amount':threshold_amount,'heading':'Личный план' if goal.get('personal_plan') else 'План подразделения' if goal.get('global_scope') else 'База мотивации',
            **_plan_progress(code, goal.get('ratio'), threshold)})
    # Use the complete branch/type basis, not the general department base
    # or the selected employee's personal share.
    bases={}
    for section in ledger.get('sections',[]):
        for metric in section.get('data',{}).get('coefficient_performance',[]):
            code=period_code(metric.get('period'))
            if code not in selected_codes:continue
            key=(code,section['kind'],metric['subdivision'],metric.get('year'))
            bases[key]=metric
    department=[]
    for (code,kind,branch,year),metric in sorted(bases.items(), key=lambda pair: pair[0][0]):
        threshold=period_value(ledger,year or ledger.get('payout_threshold_year',2026),code)
        ratio=metric.get('ratio')
        department.append({**metric,'kind':kind,'branch':branch,'threshold':threshold,
            'first_quarter':code=='1', **_plan_progress(code, ratio, threshold)})
    from .today_average_rates import GROUPS
    from .premium_period_overview import PERIODS
    labels = dict(PERIODS)
    plans = {section['kind']: section['data'].get('employee_plans', {}) for section in ledger.get('sections', [])}
    bonuses = family_bonuses(ledger)
    context['today_plan_details'] = []
    for metric in department:
        key = metric['branch'], str(metric.get('year'))
        code = period_code(metric['period'])
        detail = plans[metric['kind']].get(code, {}).get(key, {})
        families = detail.get('families') or [{'label': name} for name in GROUPS]
        context['today_plan_details'].append({
            'period': labels.get(code, metric['period']) if ledger.get('original_rules') else metric['period'],
            'department': metric, 'employee': detail.get('employee', {}),
            'families': [dict(row, potential_bonus=bonuses.get((metric['kind'], *key, code, row['label'])))
                         for row in families],
        })
    context['today_plan_periods'] = [
        dict(label=label, goals=[g for g in goals if period_code(g['period']) == code],
             department=[m for m in department if period_code(m['period']) == code])
        for code, label in PERIODS if code in selected_codes
    ]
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
