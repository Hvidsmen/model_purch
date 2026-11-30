"""Presentation of quarterly, annual and catch-up pay without adding accruals twice."""
from collections import defaultdict
from decimal import Decimal

ZERO=Decimal(0)
PAID='Премия с учётом выполнения плана'
ACCRUAL='В годовую премию'
POSSIBLE='Возможная премия'
FORECAST='При 100% плана'
FORECAST_ANNUAL='При 100% — в годовую'
QUARTER_METRICS=(PAID,ACCRUAL,POSSIBLE,FORECAST,FORECAST_ANNUAL)


def known(values):
    values=list(values)
    return sum(values,ZERO) if values and all(v is not None for v in values) else None


def enrich(display,*,include_forecast=True):
    original=display['period_columns']
    codes=[c['code'] for c in original]
    quarters=[code for code in codes if code in ('1','2','3','4')]
    columns=[dict(code=code,label=f'Премия за {code} кв.',metrics=QUARTER_METRICS) for code in quarters]
    if quarters:columns.append(dict(code='quarters',label='Итого за кварталы',metrics=QUARTER_METRICS))
    if display['show_catchup']:
        columns.extend([dict(code='annual',label='Годовая премия',metrics=('С учётом выполнения плана','Возможная годовая премия',FORECAST)),
                        dict(code='catchup',label='Доплаты за кварталы',metrics=('Доплаты с учётом выполнения плана','Возможные доплаты'))])
    columns.append(dict(code='total',label='Итого премия',metrics=(PAID,)))
    display['shareholder_premium_columns']=[{**column,'metrics':tuple(m for m in column['metrics'] if include_forecast or m not in (FORECAST,FORECAST_ANNUAL))} for column in columns]

    def forecasts(group):
        return {code:cell.get('forecast_100',{}) for code,cell in zip(codes,group['period_cells'])}

    def cells(raw,forecast,grand,links=None):
        grouped=defaultdict(list)
        for row in raw:grouped[row['code']].append(row)
        quarter_rows=[row for row in raw if row['code'] in quarters]
        annual=grouped.get('5',[])
        def quarter_values(rows,items):
            return [known(r['amount'] for r in rows),known(r.get('annual_accrual') for r in rows),
                    known(r.get('possible') for r in rows),known(f.get('quarter') for f in items),known(f.get('annual') for f in items)]
        result=[]
        for column in columns:
            code=column['code']
            if code in quarters:
                values=quarter_values(grouped.get(code,[]),[forecast.get(code,{})] if grouped.get(code) else [])
            elif code=='quarters':
                values=quarter_values(quarter_rows,[forecast.get(q,{}) for q in quarters if grouped.get(q)])
            elif code=='annual':values=[known(r['amount'] for r in annual),known(r.get('possible') for r in annual),forecast.get('5',{}).get('annual')]
            elif code=='catchup':values=[known(r['bonus'] for r in annual),known(r.get('potential_bonus') for r in annual)]
            else:values=[grand]
            result.append(dict(code=code,metrics=[dict(label=label,value=value,primary=i==0,
                url=(links or {}).get(code,'') if i==0 else '') for i,(label,value) in enumerate(zip(column['metrics'],values)) if include_forecast or label not in (FORECAST,FORECAST_ANNUAL)]))
        return result

    for section in display['team_sections']:
        raw=[];by_code=defaultdict(list)
        for employee in section['rows']:
            raw.extend(employee['rows'])
            forecast=forecasts(employee)
            links={code:cell['links'][0]['url'] for code,cell in zip(codes,employee['period_cells']) if len(cell.get('links',[]))==1}
            employee['shareholder_premium_cells']=cells(employee['rows'],forecast,employee['total'],links)
            present={r['code'] for r in employee['rows']}
            for code in present:by_code[code].append(forecast.get(code,{}))
        forecast={code:{key:known(f.get(key) for f in items) for key in ('quarter','annual')} for code,items in by_code.items()}
        section['shareholder_premium_cells']=cells(raw,forecast,section['total'])
        section['shareholder_premium_column_count']=1+len(columns)
