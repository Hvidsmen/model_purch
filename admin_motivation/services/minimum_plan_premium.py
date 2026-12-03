"""Read-only minimum plan premium for the personal report, before distribution."""
from collections import defaultdict
from decimal import Decimal


def enrich(display,ledger):
    index=defaultdict(list)
    for row in ledger.get('minimum_plan_rows',[]):
        key=(row.get('Подразделение'),row.get('АвторСделки') or '—',row['kind'],row['code'])
        index[key].append(row['annual'] if row['code']=='5' else row['quarter'])
    values=defaultdict(list)
    for row in ledger['rows']:
        key=(row['subdivision'],row['author'],row['kind'],row['code'])
        values[row['code']].extend(index.get(key,[None]))
    def total(items):
        return sum(items,Decimal(0)) if items and all(v is not None for v in items) else None
    for card in display['period_cards']:
        card['minimum_plan']=total(values[card['code']])
    display['minimum_plan']=total([card['minimum_plan'] for card in display['period_cards']])
