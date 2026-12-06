"""Subdivision totals from the same scoped premium rows and period forecasts."""
from collections import defaultdict
from .premium_forecast import total
from .annual_accrual import total as annual_total


def cards(ledger,display,periods):
    from .minimum_plan_premium import lookup
    minimum=lookup(ledger)
    rows=defaultdict(list)
    for row in ledger['rows']:
        if row['code'] in periods:rows[row['subdivision'],row['code']].append(row)
    forecasts=defaultdict(list)
    for group in ([] if ledger.get('hide_plan_targets') else display.get('registry_rows',[])):
        present={row['code'] for row in group['rows']}
        for column,cell in zip(display['period_columns'],group['period_cells']):
            if column['code'] in present:
                forecasts[group['subdivision'],column['code']].append(cell.get('forecast_100',{}))
    result=[]
    for branch in sorted({branch for branch,code in rows}):
        cells=[]
        for code in periods:
            selected=rows[branch,code]
            if not selected:continue
            cell=dict(code=code,label='Год' if code=='5' else code+' квартал',
                      annual_accrual=annual_total(selected),minimum_plan=minimum(selected))
            for key in ('amount','possible','bonus','potential_bonus','total'):
                cell[key]=total(row.get(key) for row in selected)
            for key in ('quarter','annual'):
                cell['forecast_'+key]=total(row.get(key) for row in forecasts[branch,code])
            cells.append(cell)
        result.append(dict(subdivision=branch,cells=cells))
    return result


def enrich_kind_forecasts(groups,display):
    forecasts=defaultdict(list)
    for row in display.get('registry_rows',[]):
        present={source['code'] for source in row['rows']}
        for column,cell in zip(display['period_columns'],row['period_cells']):
            if column['code'] in present:
                forecasts[row['subdivision'],row['kind'],column['code']].append(cell.get('forecast_100',{}))
    for group in groups:
        for cell in group['cells']:
            values=forecasts[group['subdivision'],group['kind'],cell['code']]
            for metric in ('quarter','annual'):
                cell['forecast_'+metric]=total(row.get(metric) for row in values)


def enrich_kind_minimums(groups,ledger):
    from .minimum_plan_premium import lookup
    minimum=lookup(ledger)
    selected=defaultdict(list)
    for row in ledger['rows']:selected[row['subdivision'],row['kind'],row['code']].append(row)
    for group in groups:
        for cell in group['cells']:
            cell['minimum_plan']=minimum(selected[group['subdivision'],group['kind'],cell['code']])
