"""Current premium vocabulary and frozen plan minima in the native detail tree."""
from collections import defaultdict
from decimal import Decimal
from .plan_premium_forecast import number
from .reports_next import period_code
from .version_thresholds import period_value, plan_highlight_threshold
from .premium_field_rules import fields,POTENTIAL,BONUS,ANNUAL

ZERO=Decimal(0)


def enrich(detail,ledger):
    codes=[period_code(p) for p in detail['periods']]
    # The last execution block uses the annual basis, not the last selected quarter.
    detail['plan_thresholds'] = [
        plan_highlight_threshold(code, period_value(ledger, ledger.get('payout_threshold_year'), code))
        for code in [*codes, '5']
    ]
    prefixed=len(ledger['sections'])>1
    suffix='RUB' if ledger['currency']=='RUB' else 'USD'
    values=defaultdict(dict)
    def path(kind,row):
        branch=row.get('Подразделение') or '—'
        return ((kind+' · ' if prefixed else '')+branch,row.get('АвторСделки') or '—',
                row.get('ГруппаПлановПродаж') or '—',row.get('ГруппаТоваров') or '—',row.get('Марка') or '—')
    def add(key,code,field,value):
        for prefix in [(),*(key[:i] for i in range(1,6))]:
            target=values[prefix].setdefault(code,{})
            if field not in target:target[field]=value
            elif target[field] is not None and value is not None:target[field]+=value
            else:target[field]=None
    def ensure(key):
        children=detail['nodes']
        for level,label in enumerate(key):
            node=next((n for n in children if n['label']==label),None)
            if node is None:
                node={'label':label,'level':level,'children':[],'values':[[None]*len(detail['headers']) for _ in range(len(codes)+1)]}
                children.append(node)
            children=node['children']
    for row in ledger.get('minimum_plan_rows',[]):
        key=path(row['kind'],row);ensure(key)
        add(key,row['code'],'minimum',row['annual'] if row['code']=='5' else row['quarter'])
    # A missing employee plan must not turn a partial sum into a known minimum.
    # Original policy transactions without an assigned author have no plan by design.
    planned={(r.get('Подразделение') or '—',r.get('АвторСделки') or '—',r['kind'],r['code']) for r in ledger.get('minimum_plan_rows',[])}
    for row in ledger['rows']:
        if (row['subdivision'],row['author'],row['kind'],row['code']) in planned:continue
        if ledger.get('original_rules') and row['kind']=='Политики' and row['author']=='—':continue
        branch=(row['kind']+' · ' if prefixed else '')+row['subdivision']
        for prefix in ((),(branch,),(branch,row['author'])):
            values[prefix].setdefault(row['code'],{})['minimum']=None
    for section in ledger['sections']:
        kind=section['kind'];source=section['data']
        for row in source.get('_source_rows',[]):
            code=period_code(row.get('КварталМотивации'))
            if code in codes:add(path(kind,row),code,'potential',number(row.get('PotentialCatchup'+suffix)) or ZERO)
        for row in source.get('_annual_rows',[]):
            key=path(kind,row);ensure(key)
            add(key,str(row.get('Квартал')),'annual',number(row.get('AnnualRUB' if suffix=='RUB' else 'AnnualUSD')))
    def total(items):
        items=list(items)
        return sum(items,ZERO) if items and all(v is not None for v in items) else None
    def decorate(node,key,blocks):
        original=[list(block) for block in blocks]
        annual=total(v.get('annual') for code,v in values[key].items() if code in '1234' and ('5' in codes or code in codes) and 'annual' in v)
        summary_potential=total(values[key].get(code,{}).get('potential',ZERO) for code in (list(c for c in codes if c!='5') or ['5'])) or ZERO
        minima=[values[key].get(code,{}).get('minimum') for code in codes]
        for index,(code,block) in enumerate(zip([*codes,'total'],blocks)):
            data=values[key].get(code,{})
            minimum=total(minima) if code=='total' else data.get('minimum')
            accrued=original[index][19] or ZERO
            potential=summary_potential if code=='total' else data.get('potential',ZERO)
            contribution=annual if code in ('5','total') else data.get('annual',ZERO)
            block[13]=minimum;block[17]=accrued
            block[18]=potential if ledger.get('original_rules') and (code in ('5','total') and potential>0 or accrued==0) else None
            block[19]=contribution
        node['premium_cells']=[]
        for code,block in zip([*codes,'total'],blocks):
            metrics=fields(block[17],block[13],block[19],block[18],code=code,original=ledger.get('original_rules'),summary=code=='total')
            metrics=[m for m in metrics if m['label']!=BONUS]
            if code=='5':metrics.insert(2,dict(label='В годовую за кварталы',value=block[19]))
            if code in ('5','total') and block[18] is not None and block[18]>0 and not any(m['label']==POTENTIAL for m in metrics):metrics.append(dict(label=POTENTIAL,value=block[18]))
            node['premium_cells'].append(dict(code=code,metrics=metrics))
    detail['premium_totals']={}
    decorate(detail['premium_totals'],(),detail['detail_totals'])
    def walk(nodes,prefix=()):
        for node in nodes:
            key=(*prefix,node['label'])
            decorate(node,key,node['values'])
            walk(node['children'],key)
    walk(detail['nodes'])
    for index,label in [(13,'Мин. премия при 100% плана'),(17,'Начислено до распределения'),(18,POTENTIAL),(19,ANNUAL)]:
        detail['headers'][index]={**detail['headers'][index],'label':label,'title':label}
    detail['premium_schema']=True
    labels=[[] for _ in range(len(codes)+1)]
    for node in [detail['premium_totals'],*detail['nodes'],*[a for b in detail['nodes'] for a in b['children']]]:
        for i,cell in enumerate(node['premium_cells']):
            for metric in cell['metrics']:
                if metric['label'] not in labels[i]:labels[i].append(metric['label'])
    detail['premium_summary_columns']=[dict(code=code,label=label,metrics=names) for code,label,names in zip([*codes,'total'],[*detail['periods'],'Итого за выбранные периоды'],labels)]
