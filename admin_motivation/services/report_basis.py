"""Small SQL-prepared execution inputs, independent of personal product filters."""
from decimal import Decimal
from .manager_detail import grouped_sql
from .reports_next import period_code
from .shareholder_personal_targets import COVERAGE
from .reports import ratio


def queries(kind):
    if kind not in ('Политики','Продажи','Директора','Кураторы'):raise ValueError('Unknown coefficient kind')
    native=grouped_sql("SELECT * FROM #share_report WHERE LTRIM(RTRIM([ТипКоэф]))=N'"+kind+"'")
    code="CASE WHEN LOWER(LTRIM(RTRIM([КварталМотивации])))=N'год' THEN 5 ELSE CAST(SUBSTRING(LTRIM([КварталМотивации]),1,1) AS int) END"
    dims='[Подразделение],[АвторСделки],[Год],[ГруппаПлановПродаж],[ГруппаТоваров],[Марка]'
    basis=f'''WITH native AS ({native}), unique_inputs AS (
 SELECT {dims},{code} AS Code,MAX([СуммаПланUSDКвартал]) AS PlanUSD,MAX([СуммаОтгрузокUSDКвартал]) AS FactUSD
 FROM native
 GROUP BY {dims},{code})
 SELECT [Подразделение],[Год],Code,CASE WHEN COUNT(PlanUSD)=COUNT(*) THEN SUM(PlanUSD) ELSE NULL END AS PlanUSD,
 CASE WHEN COUNT(FactUSD)=COUNT(*) THEN SUM(FactUSD) ELSE NULL END AS FactUSD,
 CAST(Code AS nvarchar(1))+N' квартал' AS [КварталМотивации] FROM unique_inputs GROUP BY [Подразделение],[Год],Code'''
    fields=('СуммаПланUSDКвартал','СуммаОтгрузокUSDКвартал','СуммаПланUSD','СуммаОтгрузокUSD')
    execution=f"WITH native AS ({native}) SELECT [Подразделение],[АвторСделки],[Год],[КварталМотивации],"+','.join(f'SUM([{f}]) AS [{f}]' for f in fields)+' FROM native GROUP BY [Подразделение],[АвторСделки],[Год],[КварталМотивации]'
    return basis,execution


def performance(inputs,kind,periods,*,original_rules):
    groups={}
    for row in inputs:
        quarters=groups.setdefault((row['Подразделение'],row['Год']),{})
        if str(row['Code']) in ('1','2','3','4'):quarters[str(row['Code'])]=row
    periods=list(dict.fromkeys(periods))
    coverage={code:COVERAGE[code] if original_rules else ('1','2') if code=='2' else ('4',) if code=='5' else (code,) for code in periods}
    result=[]
    for (branch,year),quarters in groups.items():
        for code,window in [*coverage.items(),*([('total',tuple(sorted({q for values in coverage.values() for q in values})))] if coverage else [])]:
            values={}
            for field in ('PlanUSD','FactUSD'):
                rows=[quarters[q] for q in window if q in quarters]
                values[field]=sum((Decimal(str(r[field])) for r in rows),Decimal(0)) if len(rows)==len(window) and all(r.get(field) is not None for r in rows) else None
            plan,fact=values['PlanUSD'],values['FactUSD']
            if all(q in quarters for q in window) and plan is not None and fact is not None:
                from .plan_execution import inputs as execution_inputs
                plan,fact=execution_inputs(plan,fact)
            result.append(dict(subdivision=branch,year=year,kind=kind,coefficient_total=True,
                formula='Общая база вида мотивации',scope_author='Всё подразделение',period='Итого' if code=='total' else 'Год' if code=='5' else code+' квартал',
                plan=plan,fact=fact,ratio=ratio(fact,plan,True) if plan is not None and fact is not None else None))
    return result


def archive_inputs(rows):
    """Same inputs as the SQL builder, for indexing an existing immutable run."""
    from collections import defaultdict
    from .manager_detail import DIMENSIONS
    unique={};execution={}
    for row in rows:
        code=period_code(row.get('КварталМотивации'))
        ekey=(row.get('Подразделение'),row.get('АвторСделки'),row.get('Год'),row.get('КварталМотивации'))
        item=execution.setdefault(ekey,{**dict(zip(('Подразделение','АвторСделки','Год','КварталМотивации'),ekey)),**{k:None for k in ('СуммаПланUSDКвартал','СуммаОтгрузокUSDКвартал','СуммаПланUSD','СуммаОтгрузокUSD')}})
        for field in ('СуммаПланUSDКвартал','СуммаОтгрузокUSDКвартал','СуммаПланUSD','СуммаОтгрузокUSD'):
            if row.get(field) is not None:item[field]=(item[field] or Decimal(0))+Decimal(str(row[field]))
        if code not in ('1','2','3','4','5'):continue
        key=tuple(row.get(k) for k in (*DIMENSIONS,'Год'))+(code,)
        item=unique.setdefault(key,{'Подразделение':row.get('Подразделение'),'Год':row.get('Год'),'Code':code,'PlanUSD':None,'FactUSD':None})
        for target,field in [('PlanUSD','СуммаПланUSDКвартал'),('FactUSD','СуммаОтгрузокUSDКвартал')]:
            if row.get(field) is not None:
                value=Decimal(str(row[field]));item[target]=max(value,item[target]) if item[target] is not None else value
    groups=defaultdict(list)
    for item in unique.values():groups[item['Подразделение'],item['Год'],item['Code']].append(item)
    inputs=[]
    for (branch,year,code),items in groups.items():
        values={k:sum((row[k] for row in items),Decimal(0)) if all(row[k] is not None for row in items) else None for k in ('PlanUSD','FactUSD')}
        inputs.append({'Подразделение':branch,'Год':year,'Code':int(code),'КварталМотивации':code+' квартал',**values})
    return inputs,list(execution.values())
