"""Read shipment-weighted rates from the selected immutable report rows."""
import re
from decimal import Decimal, InvalidOperation
from .reports_next import period_code
from .premium_period_overview import PERIODS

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


def tables(ledger):
    result=[]
    for section in ledger.get('sections',[]):
        periods={}
        for row in section.get('data',{}).get('_source_rows',[]):
            code=period_code(row.get('КварталМотивации'))
            if code not in dict(PERIODS):continue
            groups=periods.setdefault(code,{key:[{'sum':ZERO,'weight':ZERO,'missing':False} for _ in range(5)] for key in GROUPS})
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
        for code,groups in sorted(periods.items()):
            result.append({'kind':section['kind'],'period':dict(PERIODS)[code],
                'rows':[{'label':'Общая ставка','rate':average([cell for cells in groups.values() for cell in cells]),'overall':True}, *[{'label':key,'rate':average(groups[key])} for key in GROUPS]]})
    return result
