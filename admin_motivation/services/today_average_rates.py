"""Read shipment-weighted rates from the selected immutable report rows."""
import re
from decimal import Decimal, InvalidOperation
from .reports_next import period_code

GROUPS=('RAC','VRF','PROF','Остальное')
ZERO=Decimal(0)


def number(value):
    try:
        value=Decimal(str(value))
        return value if value.is_finite() else None
    except (InvalidOperation,ValueError,TypeError):return None


def group(value):
    name=re.sub(r'^\s*\d+\s*[.]\s*','',str(value or '')).strip().upper()
    match=re.match(r'^(RAC|VRF|PROF)(?:\b|_)',name)
    return match[1] if match else 'Остальное'


def add_premiums(totals, rows, currency, original_rules):
    """Use the same paid amounts and annual eligibility as the lifetime card."""
    from .reports import total
    paid, bonus = (('СуммаМотивацииRURУчетПроцента', 'ОстатокRUR') if currency == 'RUB'
                   else ('СуммаМотивацииUSDУчетПроцента', 'Остаток'))
    def identity(row):
        return row.get('Подразделение'), row.get('АвторСделки')
    annual = {identity(r) for r in rows if period_code(r.get('КварталМотивации')) == '5'} if original_rules else set()
    for row in rows:
        key = group(row.get('ГруппаПлановПродаж'))
        totals[key] += total([row], paid)
        if identity(row) in annual:
            totals[key] += total([row], bonus)


def tables(ledger):
    groups={key:[{'sum':ZERO,'weight':ZERO,'missing':False} for _ in range(5)] for key in GROUPS}
    found=False
    for section in ledger.get('sections',[]):
        data=section.get('data',{})
        source=data.get('_average_rate_rows',data.get('_source_rows',[]))
        quarters=[row for row in source if period_code(row.get('КварталМотивации')) in ('1','2','3','4')]
        # Annual rows repeat the quarter turnover; use them only for old
        # snapshots that have no quarterly rows, never add both projections.
        for row in quarters or [row for row in source if period_code(row.get('КварталМотивации'))=='5']:
            found=True
            if '_rates' in row:
                for name,(numerator,weight) in row['_rates'].items():
                    cell=groups[name][0]
                    if numerator is None:
                        cell['missing']=True
                    else:
                        cell['sum']+=numerator
                        cell['weight']+=weight
                continue
            cells=groups[group(row.get('ГруппаПлановПродаж'))]
            for i,cell in enumerate(cells):
                weight=number(row.get(f'K{i}Weight'))
                weighted=number(row.get(f'K{i}WeightedSum'))
                if weight is None or weight==0:continue
                if weighted is None:cell['missing']=True;continue
                cell['sum']+=weighted;cell['weight']+=weight
    def average(cells):
        weight=sum((cell['weight'] for cell in cells),ZERO)
        return sum((cell['sum'] for cell in cells),ZERO)/weight if weight!=0 and not any(cell['missing'] for cell in cells) else None
    if not found:return []
    cards = [
        {'label':'Общая ставка','rate':average([cell for cells in groups.values() for cell in cells]),'overall':True},
        *[{'label':key,'rate':average(groups[key])} for key in GROUPS]]
    amounts = ledger.get('family_pay')
    if amounts is not None:
        cards[0]['premium'] = ledger['lifetime_total']
        for card in cards[1:]:
            card['premium'] = amounts.get(card['label'], ZERO)
    return [{'period':'За все периоды','rows':cards}]
