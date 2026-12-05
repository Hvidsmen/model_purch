"""Partner hierarchy from saved payout contributions, with normal report scope."""
from collections import defaultdict
from decimal import Decimal
from django.core.paginator import Paginator
from . import shareholder_reports as reports
from .partner_premium_sql import VERSION
from .today_average_rates import group as family

ZERO=Decimal(0)


def known(values):
    values=list(values)
    return sum(values,ZERO) if all(v is not None for v in values) else None


def number(value):return Decimal(str(value)) if value is not None else None


def metrics(rows,periods):
    # Annual snapshots repeat physical turnover and annual contributions. When
    # year is selected, take that basis once instead of summing it with quarters.
    basis=[r for r in rows if r['_code']=='5'] if '5' in periods else rows
    return {'earned':known(r['_earned'] for r in rows),'annual':known(r['_annual'] for r in basis),
            'shipments':known(r['_shipments'] for r in basis)}


def build(run,query):
    if run.metadata.get('partner_premium_version')!=VERSION:
        return {'available':False,'rows':[],'reason':'Для этого снимка нет начислений по партнёрам. Выполните новый основной расчёт премии.'}
    periods,kinds=reports.selection(run,query);currency=query.get('currency','RUB')
    from .closing_coefficient import ReportMultipliers
    multipliers=ReportMultipliers(physical=True,mode=run.metadata.get('manager_correction_mode','legacy'))
    matching=reports.matcher(query);rows=[]
    for kind in kinds:
        source=[dict(r,ТипКоэф=kind) for r in reports.records(run,'partners_'+reports.KINDS[kind],query=query,periods=periods)
                if str(r.get('Code')) in periods and matching(r) and query.get('search','').strip().casefold() in str(r.get('АвторСделки') or '').casefold()]
        for raw in multipliers.apply(source):
            partner=raw.get('Партнер') or 'Без партнёра'
            if query.get('partner_search','').casefold() not in partner.casefold():continue
            suffix='RUR' if currency=='RUB' else 'USD'
            paid=number(raw.get('СуммаМотивации'+suffix+'УчетПроцента'));bonus=number(raw.get('ОстатокRUR' if currency=='RUB' else 'Остаток'))
            row={**raw,'kind':kind,'_code':str(raw['Code']),'partner':partner,'family':family(raw.get('ГруппаПлановПродаж')),
                '_earned':paid+bonus if paid is not None and bonus is not None else None,
                '_annual':number(raw.get('Annual'+currency)),'_shipments':number(raw.get('ОЗСUSD'))}
            rows.append(row)
    partners=defaultdict(list)
    for row in rows:partners[(row['kind'],row.get('Подразделение'),row.get('АвторСделки'),row['partner'])].append(row)
    roots=[];export=[]
    for (kind,branch,author,partner),items in sorted(partners.items(),key=lambda item:tuple(str(v or '') for v in item[0])):
        children=[]
        for label in ('RAC','VRF','PROF','Остальное'):
            selected=[r for r in items if r['family']==label]
            if not selected:continue
            products=defaultdict(list)
            for row in selected:
                key=tuple(row.get(k) or '—' for k in ('ГруппаПлановПродаж','ГруппаТоваров','Марка','Модель'))
                products[key].append(row)
            leaves=[]
            for product,source in sorted(products.items()):
                values=metrics(source,periods)
                leaves.append({'label':product[-1],'description':' · '.join(v for v in product[:-1] if v!='—'),**values})
                export.append([branch,author,kind,partner,label,*product,values['shipments'],values['earned'],values['annual']])
            children.append({'label':label,'children':leaves,**metrics(selected,periods)})
        roots.append({'label':partner,'description':' · '.join(str(v or '—') for v in (branch,author,kind)),
                      'children':children,**metrics(items,periods)})
    page=Paginator(roots,50).get_page(query.get('partner_page',1))
    links={}
    for key,value in [('previous',page.previous_page_number() if page.has_previous() else None),('next',page.next_page_number() if page.has_next() else None)]:
        if value:
            params=query.copy();params['partner_page']=value;links[key]='?'+params.urlencode()+'#today-products'
    hidden=[(key,v) for key in query for v in query.getlist(key) if key not in ('partner_search','partner_page','export')]
    return {'available':True,'rows':page,'links':links,'hidden':hidden,'search':query.get('partner_search',''),
            'totals':metrics(rows,periods),'export':export,'unknown':any(r['_earned'] is None for r in rows),'count':len(roots)}
