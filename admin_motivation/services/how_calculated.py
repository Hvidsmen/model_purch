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
        estimate=minimum_estimate(row,quarter,annual,fx) if mode=='discounts' else row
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
            position['turnover_percent']=premium_ratio(position['minimum'],position['plan'],fx)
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
            position.pop('min_rates')
            details={}
            for item in native:
                row=item['row'];rates=tuple(number(row.get(f'K{i}')) for i in range(5))
                key=(item['part'],row['code'],rates)
                detail=details.setdefault(key,dict(dates=[],plans=[],premiums=[],rates=rates,part=item['part'],code=row['code']))
                if row.get('ДатаЗакрытияСделки'):detail['dates'].append(str(row['ДатаЗакрытияСделки']))
                detail['plans'].append(number(row.get('СуммаПланUSD')))
                detail['premiums'].append(item['minimum'][item['part']])
            position['details']=[]
            for detail in details.values():
                dates=detail.pop('dates');plans=detail.pop('plans');premiums=detail.pop('premiums')
                detail.update(date=min(dates) if dates else None,date_to=max(dates) if dates else None,count=len(plans),plan=total(plans),premium=total(premiums))
                position['details'].append(detail)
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
        positions.sort(key=lambda p:(p['turnover_percent'] is None,-p['turnover_percent'] if p['turnover_percent'] is not None else ZERO,-p['minimum'] if p['minimum'] is not None else ZERO,p['planning'],p['goods'],p['brand']))
        ranked=0
        for position in positions:
            position['rank']=None
            if position['turnover_percent'] is not None and position['turnover_percent']>0 and ranked<5:
                ranked+=1;position['rank']=ranked
        person['positions']=positions
        person.pop('products')
        person['minimum']=total(p['minimum'] for p in positions)
        person['plan']=total(p['plan'] for p in positions)
        person['turnover_percent']=premium_ratio(person['minimum'],person['plan'],fx)
        person['quarter']=total(p['quarter'] for p in positions)
        person['annual']=total(p['annual'] for p in positions)
        if mode=='discounts':person['forecast']=total(p['forecast'] for p in positions)
        result.append(person)
    return sorted(result,key=lambda p:(p['branch'],p['author'],p['kind']))


def premium_ratio(premium,plan_usd,fx):
    if premium is None or plan_usd is None or plan_usd<=0 or fx is None or fx<=0:return None
    return premium/(plan_usd*fx)


def cached_plan(run,label,selection,build):
    """Small, scoped caches for immutable plans only; never actual payroll."""
    if run.state!='completed' or not run.completed_at:return build()
    import hashlib,json,pickle
    from django.core.cache import cache
    from .shareholder_scope import current
    scope=current.get()
    identity=[str(run.pk),str(run.completed_at),run.scenario,run.metadata.get('plan_forecast_version'),
        {key:run.configuration.get(key) for key in ('quarter_share','year_share','forecast_usd_rub','regional_rule')},
        scope.cache_identity() if scope else 'unrestricted',selection]
    key='how-plan-v3-turnover:'+label+':'+hashlib.sha256(json.dumps(identity,sort_keys=True,default=str).encode()).hexdigest()
    value=cache.get(key)
    if value is not None:return value
    value=build()
    if len(pickle.dumps(value))<=262144:cache.set(key,value,600)
    return value


def employee_links(run,kinds):
    def build():
        from .shareholder_reports import KINDS
        from .shareholder_scope import permits
        links={}
        for kind in kinds:
            from .report_read_models import ready,dimensions
            def source():
                if ready(run):yield from dimensions(run,'forecast_plan_'+KINDS[kind],['subdivision','author'])
                else:
                    for chunk in run.chunks.filter(dataset='forecast_plan_'+KINDS[kind]).only('payload').iterator():yield from chunk.payload
            for row in source():
                if not permits(row,kind=kind,run=run):continue
                branch=row.get('Подразделение');author=row.get('АвторСделки')
                if branch and author:links.setdefault(branch,{}).setdefault(kind,set()).add(author)
        return {branch:{kind:sorted(authors) for kind,authors in groups.items()} for branch,groups in links.items()}
    return cached_plan(run,'employees',list(kinds),build)


def selected_report(run,query,kinds):
    selection=[sorted((key,query.getlist(key)) for key in ('subdivision','author','type','currency')),list(kinds)]
    return cached_plan(run,'coefficients',selection,lambda:report(run,query,'coefficients',kinds))
