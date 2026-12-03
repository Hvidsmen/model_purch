"""Read-only full-plan explanation using immutable employee plan/rate snapshots."""
from decimal import Decimal
from .plan_premium_forecast import load,load_minimum,minimum_estimate,number

ZERO=Decimal(0)
PERIODS=['1','2','3','4','5']
PRODUCT=('ГруппаПлановПродаж','ГруппаТоваров','Марка')


def total(values):
    values=list(values)
    return sum(values,ZERO) if values and all(value is not None for value in values) else None


def report(run,query,mode,kinds):
    quarter=number(run.configuration.get('quarter_share'))
    annual=number(run.configuration.get('year_share'))
    if quarter is None or annual is None:return []
    quarter/=100;annual/=100
    fx=Decimal(1) if query.get('currency')=='USD' else number(run.configuration.get('forecast_usd_rub'))
    rows=load(run,query,PERIODS,kinds,audit=True) if mode=='discounts' else load_minimum(run,query,PERIODS,kinds)
    people={}
    for row in rows:
        identity=(row.get('Подразделение') or '—',row.get('АвторСделки') or '—',row['kind'])
        person=people.setdefault(identity,dict(branch=identity[0],author=identity[1],kind=identity[2],products={}))
        key=tuple(row.get(field) or '—' for field in PRODUCT)
        position=person['products'].setdefault(key,dict(planning=key[0],goods=key[1],brand=key[2],native=[]))
        estimate=minimum_estimate(row,quarter,annual,fx)
        position['native'].append(dict(row=row,minimum=estimate,part='annual' if row['code']=='5' else 'quarter'))
    result=[]
    for person in people.values():
        positions=[]
        for position in person['products'].values():
            native=position.pop('native');year=[r for r in native if r['part']=='annual'];quarters=[r for r in native if r['part']=='quarter']
            basis=year or quarters
            position['plan']=total(number(r['row'].get('СуммаПланUSD')) for r in basis)
            position['quarter']=total(r['minimum']['quarter'] for r in quarters) if quarters else ZERO
            position['annual']=total(r['minimum']['annual'] for r in year) if year else ZERO
            position['minimum']=total([position['quarter'],position['annual']])
            position['rates']=[]
            for i in range(5):
                values=[number(r['row'].get(f'K{i}')) for r in native]
                known=[v for v in values if v is not None]
                position['rates'].append(dict(label=f'K{i}',low=min(known) if known else None,high=max(known) if known else None,complete=len(known)==len(values)))
            position['min_rates']=[]
            for item in native:
                values=[number(item['row'].get(f'K{i}')) for i in range(5)]
                if all(v is not None and v>=0 for v in values):position['min_rates'].append(min(values))
            position['minimum_rate_low']=min(position['min_rates']) if len(position['min_rates'])==len(native) else None
            position['minimum_rate_high']=max(position['min_rates']) if len(position['min_rates'])==len(native) else None
            position['details']=[dict(date=item['row'].get('ДатаЗакрытияСделки'),code=item['row']['code'],plan=number(item['row'].get('СуммаПланUSD')),rates=[number(item['row'].get(f'K{i}')) for i in range(5)],part=item['part'],premium=item['minimum'][item['part']]) for item in native]
            if mode=='discounts':
                position['discounts']=[]
                for i in range(5):
                    def part_value(item,key):
                        parts=item['row'].get('forecast_parts',[])
                        if not parts:return ZERO if number(item['row'].get('СуммаПланUSD'))==0 else None
                        return parts[i].get(key)
                    plan=total(part_value(item,'plan') for item in basis)
                    values=[]
                    for source,share in ((quarters,quarter),(year,annual)):
                        if not source:values.append(ZERO);continue
                        amounts=[part_value(item,'premium_usd') for item in source]
                        value=total(amounts)
                        values.append(value*share*fx if value is not None and fx is not None and fx>0 else None)
                    position['discounts'].append(dict(label=f'O{i} / K{i}',plan=plan,quarter=values[0],annual=values[1],total=total(values)))
                position['forecast']=total(step['total'] for step in position['discounts'])
                position['history_scopes']=sorted({item['row'].get('forecast_scope','') for item in native})
            positions.append(position)
        positions.sort(key=lambda p:(p['minimum'] is None,-p['minimum'] if p['minimum'] is not None else ZERO,p['planning'],p['goods'],p['brand']))
        ranked=0
        for position in positions:
            position['rank']=None
            if position['minimum'] is not None and position['minimum']>0 and ranked<5:
                ranked+=1;position['rank']=ranked
        person['positions']=positions
        person.pop('products')
        person['minimum']=total(p['minimum'] for p in positions)
        person['plan']=total(p['plan'] for p in positions)
        person['quarter']=total(p['quarter'] for p in positions)
        person['annual']=total(p['annual'] for p in positions)
        if mode=='discounts':person['forecast']=total(p['forecast'] for p in positions)
        result.append(person)
    return sorted(result,key=lambda p:(p['branch'],p['author'],p['kind']))
