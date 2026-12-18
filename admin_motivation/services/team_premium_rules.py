"""Shared personal-report premium fields for team summaries and employee cells."""
from .minimum_plan_premium import enrich as minimum
from .shareholder_team_columns import known
from .premium_field_rules import fields,POTENTIAL,BONUS
from .shareholder_original_rules import potential_total
from .plan_premium_forecast import number


def enrich(display,ledger):
    minimum(display,ledger)
    display['team_premium_rules']=True
    display['premium_original_rules']=ledger.get('original_rules',False)
    for card in display['period_cards']:
        card['premium_fields']=fields(card['total'],card['minimum_plan'],card.get('annual_accrual'),card.get('potential_bonus'),card.get('bonus'),code=card['code'],original=display['premium_original_rules'])
        for item in card['type_totals']:
            rows=[row for row in ledger['rows'] if row['code']==card['code'] and row['kind']==item['kind']]
            item['premium_fields']=fields(item['total'],item.get('minimum_plan'),item.get('annual_accrual'),known(row.get('potential_bonus') for row in rows),known(row['bonus'] for row in rows),code=card['code'],original=display['premium_original_rules'])
    display['premium_fields']=fields(display['total'],display['minimum_plan'],display.get('annual_accrual'),summary=True)
    add_potential(display['premium_fields'],display.get('potential_bonus'),display['premium_original_rules'])
    employee_columns(display,ledger)


def add_potential(metrics,value,original):
    if original and value is not None and value>0 and not any(m['label']==POTENTIAL for m in metrics):
        metrics.append(dict(label=POTENTIAL,value=value))


def annual_totals(rows, currency):
    """The team table needs one annual amount per person, including unknowns."""
    field = 'AnnualRUB' if currency == 'RUB' else 'AnnualUSD'
    totals = {}
    for row in rows:
        key = (row.get('Подразделение') or '—', row.get('АвторСделки') or '—')
        amount = number(row.get(field))
        previous = totals.get(key, 0)
        totals[key] = previous + amount if previous is not None and amount is not None else None
    return totals


def employee_columns(display,ledger):
    annual_by_person={}
    currency=ledger.get('currency','USD')
    for section in ledger.get('sections',[]):
        data = section.get('data', {})
        totals = data.get('_annual_totals')
        if totals is None:
            totals = annual_totals(data.get('_annual_rows', []), currency)
        annual_by_person.update({(section['kind'], *key): amount for key, amount in totals.items()})
    def annual_for(raw):
        keys={(r['kind'],r['subdivision'],r['author']) for r in raw}
        if keys and all(key in annual_by_person for key in keys):
            return known(annual_by_person[key] for key in keys)
        return known(r.get('annual_accrual') for r in raw if r['code']!='5')

    codes=[c['code'] for c in display['period_columns']];quarters=[c for c in codes if c!='5']
    columns=[dict(code=c,label=f'Премия за {c} кв.') for c in quarters]
    if quarters:columns.append(dict(code='quarters',label='Итого за кварталы'))
    if '5' in codes:columns.append(dict(code='annual',label='Годовая премия'))
    columns.append(dict(code='total',label='Итого за выбранные периоды'))
    labels={column['code']:[] for column in columns}
    def cells(group,raw,minimums,links=None):
        result=[]
        for column in columns:
            key=column['code'];code='5' if key=='annual' else key
            selected=[r for r in raw if key=='total' or r['code'] in quarters and key=='quarters' or r['code']==code]
            accrued=known(r['total'] for r in selected)
            if key=='total':min_value=group.get('minimum_plan')
            elif key=='quarters':min_value=known(minimums.get(q) for q in quarters if any(r['code']==q for r in raw))
            else:min_value=minimums.get(code)
            metrics=fields(accrued,min_value,known(r.get('annual_accrual') for r in selected if r['code']!='5'),
                known(r.get('potential_bonus') for r in selected),known(r['bonus'] for r in selected),code=code,
                original=display.get('premium_original_rules'),summary=key in ('quarters','total'))
            if key=='annual':
                metrics=[m for m in metrics if m['label']!=BONUS]
                metrics.insert(2,dict(label='В годовую за кварталы',value=annual_for(raw)))
            if key in ('quarters','annual','total'):
                add_potential(metrics,potential_total(selected),display.get('premium_original_rules'))
            for i,metric in enumerate(metrics):
                metric.setdefault('primary',i==0)
                if i==0:metric['url']=(links or {}).get(code,'')
                if metric['label'] not in labels[key]:labels[key].append(metric['label'])
            result.append(dict(code=key,metrics=metrics))
        return result
    for section in display['team_sections']:
        for employee in section['rows']:
            minimums={c['code']:cell.get('minimum_plan') for c,cell in zip(display['period_columns'],employee['period_cells'])}
            links={c['code']:cell['links'][0]['url'] for c,cell in zip(display['period_columns'],employee['period_cells']) if len(cell.get('links',[]))==1}
            employee['shareholder_premium_cells']=cells(employee,employee['rows'],minimums,links)
        raw=[r for employee in section['rows'] for r in employee['rows']]
        minimums={c['code']:cell.get('minimum_plan') for c,cell in zip(display['period_columns'],section.get('period_summary_cells',[]))}
        section['shareholder_premium_cells']=cells(section,raw,minimums)
        section['shareholder_premium_column_count']=1+len(columns)
    display['shareholder_premium_columns']=[{**column,'metrics':tuple(labels[column['code']])} for column in columns]
