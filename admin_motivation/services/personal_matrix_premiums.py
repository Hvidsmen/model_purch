"""Use frozen premium components in the personal product hierarchy and card schema."""
from collections import defaultdict
from decimal import Decimal
from .reports_next import period_code
from .manager_detail import DIMENSIONS
from .pilot_formula import GLOBAL_SUBDIVISION
from .plan_premium_forecast import number

ZERO=Decimal(0)
PRODUCT=DIMENSIONS[2:]
NO_FORMULA='Без способа расчёта'


def total(values):
    values=list(values)
    return sum(values,ZERO) if all(v is not None for v in values) else None


def enrich(display,ledger):
    currency=ledger['currency'];suffix='RUR' if currency=='RUB' else 'USD'
    original=ledger.get('original_rules',False)
    for section in display.get('product_sections',[]):
        kind=section['kind'];codes=[period_code(label) for label in section['periods']]
        detail=next(s['data'] for s in ledger['sections'] if s['kind']==kind)
        for group in section['groups']:
            def selected(row):
                return (row.get('Подразделение') or '—')==group['branch'] and (row.get('АвторСделки') or '—')==group['author']
            raw=[r for r in detail.get('_source_rows',[]) if selected(r)]
            plans=[r for r in ledger.get('minimum_plan_rows',[]) if r['kind']==kind and selected(r)]
            annual=[r for r in detail.get('_annual_rows',[]) if selected(r)]
            formulas=defaultdict(set)
            for row in [*raw,*plans]:
                formulas[tuple(row.get(k) or '—' for k in PRODUCT)].add(str(row.get('VariationCalculate') or '').strip() or NO_FORMULA)
            events=[]
            def event(row,code,**values):
                product=tuple(row.get(k) or '—' for k in PRODUCT)
                formula=str(row.get('VariationCalculate') or '').strip()
                if not formula:
                    candidates=formulas[product]
                    formula=next(iter(candidates)) if len(candidates)==1 else NO_FORMULA
                events.append(dict(product=product,formula=formula,code=code,**values))
            for row in raw:
                code=period_code(row.get('КварталМотивации'))
                paid=number(row.get('СуммаМотивации'+suffix+'УчетПроцента')) or ZERO
                bonus=(number(row.get('ОстатокRUR' if currency=='RUB' else 'Остаток')) or ZERO) if original and code=='5' else ZERO
                event(row,code,accrued=paid+bonus,bonus=bonus,potential=number(row.get('PotentialCatchup'+currency)) or ZERO)
            for row in plans:event(row,row['code'],minimum=row['annual'] if row['code']=='5' else row['quarter'])
            for row in annual:
                code=str(row['Квартал'])
                if code in codes:event(row,code,annual=number(row.get('AnnualRUB' if currency=='RUB' else 'AnnualUSD')) or ZERO)
            # Keep actual execution metrics/links. Add plan-only or annual-only
            # products rather than losing them or allocating them to actual sales.
            if not group.get('formula_groups'):
                group['formula_groups']=[dict(label=NO_FORMULA,source_label=NO_FORMULA,level=1,
                    children=group['children'],metrics=group['metrics'],total_metrics=group['total_metrics'])]
            roots=group['formula_groups']
            for item in events:
                nodes=roots
                for level,label in enumerate((item['formula'],*item['product']),1):
                    node=next((n for n in nodes if n.get('source_label',n['label'])==label),None)
                    if node is None:
                        node=dict(label=label,source_label=label,level=level,children=[],metrics=[{} for _ in codes],total_metrics={})
                        nodes.append(node)
                    nodes=node['children']
            def sum_field(rows,key):
                return total(r[key] for r in rows if key in r)
            def premiums(rows,code):
                subset=[r for r in rows if r['code']==code]
                accrued=sum_field(subset,'accrued')
                return dict(accrued=accrued,minimum=sum_field(subset,'minimum') if any(r['code']==code for r in plans) else None,
                    annual=sum_field(subset,'annual') if code!='5' else None,
                    potential=sum_field(subset,'potential') if accrued==0 else None,
                    bonus=sum_field(subset,'bonus'))
            def fill(node,rows):
                node['premium_periods']=[]
                for index,code in enumerate(codes):
                    metric=node['metrics'][index]
                    node['premium_periods'].append({**metric,**premiums(rows,code)})
                node['premium_summary']={**node['total_metrics'],
                    'accrued':total(p['accrued'] for p in node['premium_periods']),
                    'minimum':total(p['minimum'] for p in node['premium_periods']),
                    'annual':sum_field((r for r in rows if r['code']!='5'),'annual') if any(c!='5' for c in codes) else None}
                def walk(nodes,subset):
                    for child in nodes:
                        label=child.get('source_label',child['label']);level=child['level']
                        selected=[r for r in subset if (r['formula'] if level==1 else r['product'][level-2])==label]
                        fill(child,selected)
                walk(node.get('formula_groups',node.get('children',[])),rows)
            fill(group,events)
            # A department-only row repeats the branch target at every empty
            # product level. Keep the source and totals intact, including for
            # older snapshots. Check individual amounts before any netting.
            def has_product_or_premium(item):
                return (any(str(value).strip() not in ('', '—') for value in item['product'])
                        or any(item.get(key) for key in ('minimum','annual','accrued','bonus','potential')))

            for root in list(roots):
                if root.get('source_label',root['label']) != GLOBAL_SUBDIVISION:
                    continue
                if any(metric.get('possible') for metric in root['premium_periods']):
                    continue
                if not any(has_product_or_premium(item) for item in events if item['formula']==GLOBAL_SUBDIVISION):
                    roots.remove(root)
        columns=[]
        for code,label in zip(codes,section['periods']):
            fields=[('minimum','Мин. премия при 100% плана'),('remaining','Осталось до 100%, USD'),
                    ('ratio','Выполнение мотивации'),('accrued','Начислено до распределения')]
            if original and code!='5':fields.append(('annual','В годовую премию'))
            if original and total(r['total'] for r in ledger['rows'] if r['kind']==kind and r['code']==code)==0:fields.append(('potential','+ к годовой при вып. плана'))
            if original and code=='5':fields.append(('bonus','Доплата к выплате'))
            columns.append(dict(code=code,label=label,key=str(len(columns)),fields=fields,count=len(fields)))
        fields=[('minimum','Мин. премия при 100% плана'),('remaining','Осталось до 100%, USD'),
                ('ratio','Выполнение мотивации'),('accrued','Начислено до распределения')]
        if original:fields.append(('annual','В годовую премию'))
        section['premium_columns']=[*columns,dict(code='total',key='total',label='Итого за выбранные периоды',fields=fields,count=len(fields))]
        section['premium_metric_count']=sum(c['count'] for c in section['premium_columns'])
        def cells(node):
            node['premium_cells']=[]
            for column,values in zip(section['premium_columns'],[*node['premium_periods'],node['premium_summary']]):
                for key,label in column['fields']:
                    node['premium_cells'].append(dict(key=key,label=label,period=column['key'],value=values.get(key),plan=values.get('plan'),fact=values.get('fact'),status=values.get('status',''),execution=key in ('remaining','ratio')))
            for child in node.get('formula_groups',node.get('children',[])):cells(child)
        for group in section['groups']:cells(group)
