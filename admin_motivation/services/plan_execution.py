"""Missing sales target uses actual turnover; absent actual turnover yields 0%."""
from decimal import Decimal
import re
from django.core.exceptions import ValidationError

VERSION='missing-plan-is-actual-v1'


def inputs(plan,fact):
    fact=Decimal(str(fact or 0))
    plan=Decimal(str(plan)) if plan is not None else Decimal(0)
    if plan==0:plan=fact
    return plan,fact


def execution(plan,fact):
    plan,fact=inputs(plan,fact)
    return fact/plan if plan else Decimal(0)


def sql_ratio(fact,plan):
    return '(CASE WHEN COALESCE('+fact+',0)=0 THEN 0.0 WHEN COALESCE('+plan+',0)=0 THEN 1.0 ELSE '+fact+'/NULLIF('+plan+',0) END)'


def patch(source):
    """Change only recognized private plan/fact SUM ratios, never plan amounts."""
    from .pilot_formula import mask_sql
    # The legacy one-dollar denominator is not a real sales target.
    legacy=re.compile(r'SUM\s*\(\s*IIF\s*\(\s*(\[?СуммаПланUSD(?:КварталFC)?\]?)\s*=\s*0\s*,\s*1\s*,\s*\1\s*\)\s*\)',re.I)
    code=mask_sql(source)
    edits=[(m.start(),m.end(),'SUM('+m[1]+')') for m in legacy.finditer(source) if code[m.start():m.start()+3].upper()=='SUM']
    for start,end,value in reversed(edits):source=source[:start]+value+source[end:]
    qualifier=r'(?:\w+\s*\.\s*)?'
    window=r'(?:\s+OVER\s*\([^()]*\))?'
    fact=r'SUM\s*\(\s*'+qualifier+r'\[?СуммаОтгрузокUSD(?:КварталFC)?\]?\s*\)'+window
    plan=r'SUM\s*\(\s*'+qualifier+r'\[?СуммаПланUSD(?:КварталFC)?\]?\s*\)'+window
    pattern=re.compile(r'(?P<fact>'+fact+r')\s*/\s*(?:NULLIF\s*\(\s*(?P<safe>'+plan+r')\s*,\s*0\s*\)|(?P<plain>'+plan+r'))',re.I)
    code=mask_sql(source);edits=[]
    for match in pattern.finditer(source):
        if code[match.start():match.start()+3].upper()!='SUM':continue
        edits.append((match.start(),match.end(),sql_ratio(match['fact'],match['safe'] or match['plain'])))
    if not edits:raise ValidationError('Не найдены поддерживаемые проверки план-факта. Новое правило отсутствующего плана не применено.')
    for start,end,value in reversed(edits):source=source[:start]+value+source[end:]
    return source
