"""Read-only minimum plan premium for the personal report, before distribution."""
from collections import defaultdict
from decimal import Decimal


def total(items):
    items=list(items)
    return sum(items,Decimal(0)) if items and all(value is not None for value in items) else None


def lookup(ledger):
    index=defaultdict(list)
    for row in ledger.get('minimum_plan_rows',[]):
        key=(row.get('Подразделение'),row.get('АвторСделки') or '—',row['kind'],row['code'])
        index[key].append(row['annual'] if row['code']=='5' else row['quarter'])
    def value(rows):
        values=[]
        for row in rows:
            key=(row['subdivision'],row['author'],row['kind'],row['code'])
            # Original-author transactions without an assigned policy plan stay
            # in actual payroll, but cannot invalidate other employees' plans.
            if key not in index and ledger.get('original_rules') and row['kind']=='Политики' and row['author']=='—':
                continue
            values.extend(index.get(key,[None]))
        return total(values)
    return value


def enrich(display,ledger):
    value=lookup(ledger)
    for card in display['period_cards']:
        card['minimum_plan']=value(row for row in ledger['rows'] if row['code']==card['code'])
        for item in card.get('type_totals',[]):
            item['minimum_plan']=value(row for row in ledger['rows'] if row['code']==card['code'] and row['kind']==item['kind'])
    display['minimum_plan']=total(card['minimum_plan'] for card in display['period_cards'])
    for item in display.get('type_totals',[]):
        item['minimum_plan']=value(row for row in ledger['rows'] if row['kind']==item['kind'])
    for group in [*display.get('employees',[]),*display.get('registry_rows',[])]:
        group['minimum_plan']=value(group['rows'])
        for column,cell in zip(display.get('period_columns',[]),group.get('period_cells',[])):
            cell['minimum_plan']=value(row for row in group['rows'] if row['code']==column['code'])
    for section in display.get('team_sections',[]):
        rows=[row for row in ledger['rows'] if row['kind']==section['kind']]
        section['minimum_plan']=value(rows)
        for column,cell in zip(display.get('period_columns',[]),section.get('period_summary_cells',[])):
            cell['minimum_plan']=value(row for row in rows if row['code']==column['code'])
