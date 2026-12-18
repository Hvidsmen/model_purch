"""Frozen informational DPP/HEAT plan/fact; never used as payout gates."""
from collections import defaultdict
from decimal import Decimal
from .plan_premium_forecast import number
from .reports_next import period_code

VERSION='dpp-heat-v1'
SLICES=(('dpp','Канал ДПП'),('heat','Товары HEAT'))
PRODUCTS=(('planning','ГруппаПлановПродаж'),('goods','ГруппаТоваров'),('brand','Марка'))


def snapshot_sql(source,slice_name):
    from .motivation_performance import period_coverage
    from .motivation_exclusions import group_sql
    predicates={'dpp':"UPPER(LTRIM(RTRIM(pf.[Канал])))=N'ДПП'",'heat':group_sql('pf.[ГруппаПлановПродаж]')+"=N'HEAT'"}
    predicate=predicates[slice_name]
    dimensions=','.join('pf.['+field+']' for _,field in PRODUCTS)
    def amount(field):
        return f"SUM(CASE WHEN pf.[ТипКоэф] IS NULL THEN NULL WHEN {predicate} THEN pf.[{field}] ELSE 0 END)"
    return (f'WITH input_rows AS ({source}), contexts AS (SELECT DISTINCT [Подразделение],[Год],[КварталМотивации] FROM input_rows) '
            f'SELECT c.[Подразделение],c.[Год],c.[КварталМотивации],{dimensions},'
            f"{amount('СуммаПланUSD')} AS Plan_,{amount('СуммаОтгрузокUSD')} AS Fact_ "
            'FROM contexts c LEFT JOIN #share_plan_fact pf ON pf.[Подразделение]=c.[Подразделение] AND pf.[Год]=c.[Год] '
            "AND LTRIM(RTRIM(pf.[ТипКоэф]))=N'Продажи' AND ("+period_coverage('c')+') '
            f'GROUP BY c.[Подразделение],c.[Год],c.[КварталМотивации],{dimensions}')


def same_totals(left,right):
    # SQL SUM(float) can differ across independently saved kind projections.
    # Keep the original value once; tolerate only sub-cent numerical noise.
    return all(a==b if a is None or b is None else abs(a-b)<=Decimal('0.00001')
               for a,b in zip(left,right))


def read(run,query,periods,kinds,rows):
    from .shareholder_reports import records,KINDS
    contexts={(r['subdivision'],str(run.configuration.get('fact_year',2026)),r['code']):r['period'] for r in rows}
    if not contexts:
        return []
    codes={key[2] for key in contexts}
    found={}
    from django.http import QueryDict
    branches = QueryDict(mutable=True)
    branches.setlist('subdivision', sorted({key[0] for key in contexts if key[0]}))
    filters = [(column, set(query.getlist(field))) for field,column in PRODUCTS if query.getlist(field)]
    for kind in kinds:
        for name,label in SLICES:
            grouped=defaultdict(list);present={}
            # Keep every product for the presence check even with a product filter.
            for row in records(run,'dept_'+name+'_'+KINDS[kind],query=branches,periods=codes):
                key=(row['Подразделение'],str(row['Год']),period_code(row['КварталМотивации']))
                if key not in contexts:continue
                present[key]=present.get(key,False) or (row.get('Plan_') is not None and row.get('Fact_') is not None)
                if not filters or all(row.get(column) in values for column,values in filters):grouped[key].append(row)
            for key in present:
                values=[]
                for field in ('Plan_','Fact_'):
                    amounts=[number(r.get(field)) for r in grouped[key]]
                    values.append(sum(amounts,Decimal(0)) if present[key] and all(v is not None for v in amounts) else None)
                identity=(name,*key);value=tuple(values)
                if identity not in found:found[identity]=value
                elif not same_totals(found[identity],value):found[identity]=(None,None)
    result=[]
    for name,label in SLICES:
        for key,period in contexts.items():
            plan,fact=found.get((name,*key),(None,None))
            result.append(dict(kind=label,subdivision=key[0],year=int(key[1]),period=period,plan=plan,fact=fact,diagnostic=True))
    return result


def cards(items,*,cumulative=False):
    from .team_target_layout import period_cards
    groups={}
    for item in items:
        key=(item['kind'],item['subdivision'],item['year']);plan,fact=item['plan'],item['fact']
        row=groups.setdefault(key,{**item,'title':item['kind'],'display_targets':[]})
        ratio=fact/plan if plan is not None and plan>0 and fact is not None else None
        row['display_targets'].append(dict(label=item['period'],code=period_code(item['period']),plan=plan,fact=fact,ratio=ratio,
            remaining=max(plan-fact,Decimal(0)) if plan is not None and plan>0 and fact is not None else None,
            progress=min(max(ratio*100,0),100) if ratio is not None else 0))
    for row in groups.values():row['display_targets']=period_cards(row['display_targets'],cumulative=cumulative,merge_unknown=cumulative)
    return list(groups.values())
