"""Participation plan by motivation kind, from saved calculation bases only."""
from decimal import Decimal
from urllib.parse import urlencode
from .plan_report import DIMENSIONS
from .motivation_exclusions import KINDS
from .plan_premium_forecast import number

ZERO=Decimal(0)


def basis(calculation,kind):
    data=calculation.get(kind) if isinstance(calculation,dict) else None
    if not isinstance(data,dict):return None
    if kind in ('Политики','Продажи'):
        segments=[data.get(f'O{i}') for i in range(5)]
        if not all(isinstance(part,dict) for part in segments):return None
        amounts=[number(part.get('usd')) for part in segments]
        return sum(amounts,ZERO) if all(v is not None for v in amounts) else None
    employees=data.get('employees')
    if not isinstance(employees,list):return None
    # Multiple employees can participate in one plan. Count each physical base
    # once, rather than multiplying turnover by the number of recipients.
    bases={}
    for employee in employees:
        if not isinstance(employee,dict):return None
        amounts=employee.get('segment_amounts')
        if not isinstance(amounts,list) or len(amounts)!=5:return None
        values=tuple(number(v) for v in amounts)
        if any(v is None for v in values):return None
        key=employee.get('subdivision','') if kind=='Кураторы' else ''
        if key in bases and bases[key]!=values:return None
        bases[key]=values
    return sum((sum(values,ZERO) for values in bases.values()),ZERO)


def summed(values):
    values=list(values)
    return sum(values,ZERO) if all(v is not None for v in values) else None


def type_report(scenario,params):
    from .subdivision_aliases import mapping,canonical,expand
    from .subdivision_scope import included
    aliases=mapping()
    fields=(*DIMENSIONS,'amount_usd','calculation')
    base=scenario.lines.exclude(subdivision='')
    source=[]
    for line in base.values(*fields).iterator(chunk_size=1000):
        active=included(line['subdivision'],aliases)
        values={kind:basis(line['calculation'],kind) for kind in KINDS}
        if not active:
            if not line['calculation'].get('Кураторы',{}).get('employees'):continue
            values.update({kind:ZERO for kind in KINDS if kind!='Кураторы'})
        source.append({**line,'subdivision':canonical(line['subdivision'],aliases),'bases':values,
                       'common_plan':line['amount_usd'] if active else ZERO})
    filters={field:params.get(field,'').strip() for field in DIMENSIONS}
    choices={field:sorted({r[field] for r in source}) for field in DIMENSIONS}
    selected=[r for r in source if all(not value or r[field]==value for field,value in filters.items())]
    grouped={}
    for row in selected:grouped.setdefault(row['subdivision'],[]).append(row)
    def amounts(rows):return [dict(kind=kind,amount=summed(r['bases'][kind] for r in rows)) for kind in KINDS]
    rows=[dict(subdivision=branch,values=amounts(parts)) for branch,parts in sorted(grouped.items())]
    query={'scope':'types',**{k:v for k,v in filters.items() if v}}
    links={}
    for mode in ('global','subdivisions','types'):
        target={**query,'scope':mode}
        if mode=='global':target.pop('subdivision',None)
        links[mode]='?'+urlencode(target)
    lines=base
    for field,value in filters.items():
        if value:lines=lines.filter(subdivision__in=expand(value,aliases)) if field=='subdivision' else lines.filter(**{field:value})
    return dict(type_rows=rows,type_totals=amounts(selected),type_pending=sum(any(v is None for v in r['bases'].values()) for r in selected),
        common_plan=sum((r['common_plan'] for r in selected),ZERO),filters=filters,filter_choices=choices,
        excel_url='?'+urlencode({**query,'export':'xlsx'}),scope_links=links,export_url='?'+urlencode({**query,'export':'csv'}),report_lines=lines)
