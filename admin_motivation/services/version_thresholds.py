"""Dated payout thresholds, exported with coefficient versions and frozen per run."""
import re
from decimal import Decimal
from django.core.exceptions import ValidationError
from .pilot_formula import mask_sql

TABLE='motivation.PortalPayoutThresholds'
TABLE_SQL=f"IF OBJECT_ID(N'{TABLE}',N'U') IS NULL CREATE TABLE {TABLE}(Date_ date NOT NULL PRIMARY KEY,Threshold_ decimal(9,8) NOT NULL);"


def timeline():
    from ..models import GlobalCoeffVersion
    return [dict(date=v.effective_from.isoformat(),threshold=str(v.payout_threshold),version=v.pk)
        for v in GlobalCoeffVersion.objects.filter(status='approved').order_by('effective_from','pk')]


def for_date(rows,on_date,fallback=Decimal('.8')):
    matches=[row for row in rows if row['date']<=str(on_date)]
    return Decimal(max(matches,key=lambda r:r['date'])['threshold']) if matches else Decimal(str(fallback))


def export(cursor,versions):
    cursor.execute(TABLE_SQL)
    cursor.execute(f'DELETE FROM {TABLE}')
    if versions:cursor.executemany(f'INSERT INTO {TABLE}(Date_,Threshold_) VALUES (?,?)',[(v.effective_from,str(v.payout_threshold)) for v in versions])


DATE_EXPRESSION="EOMONTH(DATEFROMPARTS([Год],CASE WHEN [Квартал] BETWEEN 1 AND 4 THEN [Квартал]*3 ELSE 12 END,1))"


def date_expression(period=None):
    return DATE_EXPRESSION if period is None else f'EOMONTH(DATEFROMPARTS([Год],{min(4,int(period))*3},1))'


def lookup(table=TABLE,period=None):
    return (f"COALESCE((SELECT TOP (1) vt.Threshold_ FROM {table} vt "
        f"WHERE vt.Date_<={date_expression(period)} ORDER BY vt.Date_ DESC),@PayoutThreshold)")


def unpatch(source):
    for period in (None,1,2,3,4,5):source=source.replace(lookup(period=period),'@PayoutThreshold')
    return source


def patch(source,table=TABLE,required=False):
    """Only replace parameterized payout comparisons; leave monetary 80/20 shares intact."""
    mask=mask_sql(source)
    matches=list(re.finditer(r'<\s*(@PayoutThreshold)\b',mask,re.I))
    if required and not matches and 'PortalPayoutThresholds' not in source and table not in source:
        raise ValidationError('Не распознаны пороги выплаты. Обновите задания основного расчёта.')
    edits=[];depth=0;active={}
    events=iter(re.finditer(r'\bSELECT\b|[();]',mask,re.I));event=next(events,None)
    for match in matches:
        while event is not None and event.start()<match.start():
            token=event.group().upper()
            if token=='(':depth+=1
            elif token==')':active.pop(depth,None);depth-=1
            elif token==';':active.clear()
            else:active[depth]=event.start()
            event=next(events,None)
        if not active:raise ValidationError('Не найдена проекция периода для порога выплаты.')
        scope_start=active[max(active)]
        # Period labels belong to this UNION projection, not a later period.
        tail=source[scope_start:]
        end_match=re.search(r'\bUNION\b|;',mask[scope_start:],re.I)
        if end_match:tail=tail[:end_match.start()]
        label=re.search(r"N?'([^']+)'\s+(?:AS\s+)?\[?КварталМотивации\]?",tail,re.I)
        if re.search(r'\bYearEligible\b',tail,re.I):period=5
        elif label:
            period=int(label[1][0]) if label[1][0] in '1234' else 5 if label[1].strip().casefold()=='год' else None
        else:period=None
        if period is None:raise ValidationError('Не распознан период порога выплаты. Исходный расчёт не изменён.')
        start,end=match.span(1);edits.append((start,end,lookup(table,period)))
    for start,end,value in reversed(edits):source=source[:start]+value+source[end:]
    return source


def prepare_shareholder(cursor,rows):
    cursor.execute('CREATE TABLE #share_payout_thresholds(Date_ date NOT NULL PRIMARY KEY,Threshold_ decimal(9,8) NOT NULL);')
    if rows:cursor.executemany('INSERT INTO #share_payout_thresholds VALUES (?,?)',[(r['date'],r['threshold']) for r in rows])


def period_value(ledger,year,code):
    from datetime import date
    from calendar import monthrange
    fallback=ledger.get('payout_threshold')
    rows=ledger.get('payout_threshold_timeline',[])
    if not rows:return fallback
    try:
        month=min(4,max(1,int(code)))*3
        on_date=date(int(year),month,monthrange(int(year),month)[1]).isoformat()
    except (ValueError,TypeError):return fallback
    cutoff=ledger.get('payout_threshold_as_of')
    if cutoff:on_date=min(on_date,str(cutoff))
    return for_date(rows,on_date,fallback if fallback is not None else Decimal('.8'))
