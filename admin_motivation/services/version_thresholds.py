"""Dated payout thresholds, exported with coefficient versions and frozen per run."""
import re
from decimal import Decimal
from django.core.exceptions import ValidationError
from .pilot_formula import mask_sql

PLAN_REFERENCE = Decimal('0.8')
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


def projection_period(tail):
    # Comments between a value and its alias are valid T-SQL. Keep quoted text
    # while removing comments, so unrelated strings do not become SQL tokens.
    clean=re.sub(r"--[^\n]*|/\*[\s\S]*?\*/|N?'(?:''|[^'])*'",
        lambda m:' '*len(m[0]) if m[0].startswith(('--','/*')) else m[0],tail,flags=re.I)
    code=mask_sql(clean)
    if re.search(r'\bYearEligible\b',code,re.I):return 5
    literal=r"N?'((?:''|[^'])*)'"
    alias=r'\[?КварталМотивации\]?'
    labels=[m[1] for m in re.finditer(literal+r'\s+(?:AS\s+)?'+alias,clean,re.I)]
    labels.extend(m[1] for m in re.finditer(alias+r'\s*=\s*'+literal,clean,re.I))
    periods=set()
    for value in labels:
        value=value.strip().casefold()
        if re.fullmatch(r'год(?:овая премия)?',value):periods.add(5)
        else:
            match=re.match(r'([1-4])(?:\s|$)',value)
            if match:periods.add(int(match[1]))
    if len(periods)==1:return next(iter(periods))
    if len(periods)>1:return None
    # Native quarter projections explicitly select their money with IIF(Квартал=N,...).
    # This is stronger evidence than guessing from the last SELECT or a nearby UNION.
    quarters={int(m[1]) for m in re.finditer(r'\bIIF\s*\(\s*(?:[\w\[\]]+\s*\.\s*)?\[?Квартал\]?\s*=\s*([1-4])\s*,',code,re.I)}
    return next(iter(quarters)) if len(quarters)==1 else None


def projection_tail(source,mask,start):
    # Only boundaries at this SELECT's own nesting level terminate its period.
    # A UNION inside a scalar subquery must not cut off the outer period alias.
    depth=0
    for event in re.finditer(r'\bSELECT\b|\bUNION\b|[();]',mask[start:],re.I):
        token=event.group().upper()
        if token=='(':depth+=1
        elif token==')':
            if depth==0:return source[start:start+event.start()]
            depth-=1
        elif depth==0 and (token in ('UNION',';') or (token=='SELECT' and event.start()>0)):
            return source[start:start+event.start()]
    return source[start:]


def payout_scope_period(source,mask,active):
    """A factored payout guard belongs to its directly consuming projection."""
    level=max(active)
    inner_start=active[level]
    inner=projection_tail(source,mask,inner_start)
    end=inner_start+len(inner)
    # Accept the native BelowThreshold derived table only, rather than guessing
    # a period for arbitrary scalar subqueries from their surrounding SELECT.
    if not re.search(r'\bAS\s+\[?BelowThreshold\]?\b',mask[inner_start:end],re.I):return None
    if not re.match(r'\)\s+(?:AS\s+)?\[?payout_scope\]?\b',mask[end:],re.I):return None
    parent_start=active.get(level-1)
    if parent_start is None:return None
    if not re.search(r'\bFROM\s*\(\s*$',mask[parent_start:inner_start],re.I):return None
    parent=projection_tail(source,mask,parent_start)
    if not re.search(r'\bpayout_scope\s*\.\s*BelowThreshold\b',mask_sql(parent),re.I):return None
    return projection_period(parent)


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
        tail=projection_tail(source,mask,active[max(active)])
        period=projection_period(tail)
        if period is None:period=payout_scope_period(source,mask,active)
        if period is None:
            line=source.count('\n',0,match.start())+1
            raise ValidationError(f'Не распознан период порога выплаты (THR-PERIOD-02, строка SQL {line}). Исходный расчёт не изменён.')
        start,end=match.span(1);edits.append((start,end,lookup(table,period)))
    for start,end,value in reversed(edits):source=source[:start]+value+source[end:]
    return source


def prepare_shareholder(cursor,rows):
    cursor.execute('CREATE TABLE #share_payout_thresholds(Date_ date NOT NULL PRIMARY KEY,Threshold_ decimal(9,8) NOT NULL);')
    if rows:cursor.executemany('INSERT INTO #share_payout_thresholds VALUES (?,?)',[(r['date'],r['threshold']) for r in rows])


def plan_highlight_threshold(code, threshold):
    """Use a fixed visual reference in Q1, when the payout gate is disabled."""
    return PLAN_REFERENCE if code == '1' else threshold


def highlight_low_plan(code, ratio, threshold):
    limit = plan_highlight_threshold(code, threshold)
    return ratio is not None and limit is not None and ratio < limit


def below_threshold(code, ratio, threshold):
    return code != '1' and ratio is not None and threshold is not None and ratio < threshold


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
