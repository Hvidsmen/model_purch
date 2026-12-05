"""Save partner contributions against native product-level payout results."""
from .shareholder_reports import KINDS

VERSION='partner-premiums-v1'
KEYS=('Подразделение','АвторСделки','Год','ГруппаПлановПродаж','ГруппаТоваров','Марка','ТипКоэф','VariationCalculate')


def columns(alias,fields=KEYS):return ','.join(f'{alias}.[{key}]' for key in fields)


def join(left,right,fields=KEYS):
    return ' AND '.join(f'({left}.[{key}]={right}.[{key}] OR ({left}.[{key}] IS NULL AND {right}.[{key}] IS NULL))' for key in fields)


def snapshot_sql(kind,mode,original=False):
    if kind not in KINDS or mode not in ('combined','separate'):raise ValueError('Unsupported partner snapshot')
    from .motivation_exclusions import sql_allowed
    from .subdivision_scope import sql_predicate
    participation=sql_allowed(kind,group_expression='f.[ГруппаПлановПродаж]',channel_expression='f.[Канал]')
    scope=sql_predicate('f.[Подразделение]')
    dims=','.join('['+key+']' for key in KEYS)
    code="CASE WHEN LOWER(LTRIM(RTRIM([КварталМотивации])))=N'год' THEN 5 ELSE CAST(SUBSTRING(LTRIM([КварталМотивации]),1,1) AS int) END"
    branch="CASE WHEN f.[Подразделение]=N'ТЕРМОТРЕЙД' THEN N'Д-Москва' ELSE f.[Подразделение] END" if mode=='combined' and kind!='Кураторы' else 'f.[Подразделение]'
    base=','.join((branch+' AS [Подразделение]',*(("LTRIM(RTRIM(f.[ТипКоэф])) AS [ТипКоэф]" if key=='ТипКоэф' else f'f.[{key}]') for key in KEYS[1:]),'f.[Квартал]',"COALESCE(NULLIF(LTRIM(RTRIM(f.[Партнер])),N''),N'Без партнёра') AS Partner",'f.[Модель] AS Model','f.[СуммаОтгрузокUSD] AS Shipments'))
    def premium(field,share):
        value=f'f.[{field}]*cfg.{share}'
        return value if original else f'CASE WHEN {value}<0 THEN 0 ELSE {value} END'
    money=','.join(premium(field,share)+' AS '+name for name,field,share in (
        ('QUSD','СуммаМотивацииUSD','QuarterShare'),('YUSD','СуммаМотивацииUSD','YearShare'),
        ('QRUB','AmountRURMotive','QuarterShare'),('YRUB','AmountRURMotive','YearShare')))
    sums=','.join(f'SUM([{field}]) AS {name}' for name,field in (
        ('PossibleUSD','СуммаМотивацииUSD'),('PaidUSD','СуммаМотивацииUSDУчетПроцента'),
        ('PossibleRUB','СуммаМотивацииRUR'),('PaidRUB','СуммаМотивацииRURУчетПроцента'),
        ('LegacyBonusUSD','Остаток'),('LegacyBonusRUB','ОстатокRUR')))
    fkeys=dims+',Partner,Model'
    fact_sums=lambda year:','.join(f'SUM({source}) AS {target}' for source,target in (
        ('Shipments','Shipments'),('YUSD' if year else 'QUSD','PossibleUSD'),('YRUB' if year else 'QRUB','PossibleRUB'),('YUSD','AnnualUSD'),('YRUB','AnnualRUB')))
    gates=(f'SELECT {dims},MIN(CAST(YearEligible AS int)) AS Eligible FROM #share_eligibility WHERE LTRIM(RTRIM([ТипКоэф]))=N\'{kind}\' GROUP BY {dims}' if original else f'SELECT {dims},0 AS Eligible FROM R WHERE Code=5')
    def paid(currency):
        # Q1 is unconditional even when signed contributions cancel to zero.
        empty=f'WHEN f.Code=1 THEN f.Possible{currency}'
        if original:empty+=f' WHEN f.Code=5 AND g.Eligible=1 THEN f.Possible{currency} WHEN f.Code=5 AND g.Eligible=0 THEN 0'
        return f'CASE WHEN r.Possible{currency}<>0 THEN f.Possible{currency}*r.Paid{currency}/r.Possible{currency} {empty} WHEN f.Possible{currency}=0 AND r.Paid{currency}=0 THEN 0 ELSE NULL END'
    paid_fields=','.join(paid(c)+' AS Paid'+c for c in ('USD','RUB'))
    gap_fields=','.join(f'CASE WHEN r.Possible{c}-r.Paid{c}>0 THEN CASE WHEN r.Possible{c}<>0 THEN f.Possible{c}*(r.Possible{c}-r.Paid{c})/r.Possible{c} ELSE NULL END ELSE 0 END AS Gap{c}' for c in ('USD','RUB'))
    gap_sums=','.join(f'CASE WHEN COUNT(Gap{c})=COUNT(*) THEN SUM(Gap{c}) ELSE NULL END AS Gap{c}' for c in ('USD','RUB'))
    def bonus(currency):
        if original:return f'CASE WHEN p.Code=5 AND g.Eligible=1 THEN (CASE WHEN q.[Год] IS NULL THEN 0 ELSE q.Gap{currency} END) ELSE 0 END'
        return f'CASE WHEN p.Code=5 AND r.Possible{currency}<>0 THEN p.Possible{currency}*r.LegacyBonus{currency}/r.Possible{currency} WHEN p.Code=5 AND r.LegacyBonus{currency}<>0 THEN NULL ELSE 0 END'
    bonus_fields=','.join(bonus(c)+' AS Bonus'+c for c in ('USD','RUB'))
    expected_bonus=lambda c:(f'CASE WHEN g.Eligible=1 THEN COALESCE(q.Gap{c},0) ELSE 0 END' if original else 'r.LegacyBonus'+c)
    expected_gap_sums=','.join(f'SUM(CASE WHEN Possible{c}-Paid{c}>0 THEN Possible{c}-Paid{c} ELSE 0 END) AS Gap{c}' for c in ('USD','RUB'))
    residual=','.join(f'r.Paid{c}-COALESCE(a.Paid{c},0) AS Paid{c},CASE WHEN r.Code=5 THEN {expected_bonus(c)} ELSE 0 END-COALESCE(a.Bonus{c},0) AS Bonus{c},NULL AS Annual{c}' for c in ('USD','RUB'))
    totals=','.join(f'SUM(Paid{c}) AS Paid{c},SUM(Bonus{c}) AS Bonus{c}' for c in ('USD','RUB'))
    output=', '.join(('Shipments AS [ОЗСUSD]', 'PaidUSD AS [СуммаМотивацииUSDУчетПроцента]', 'PaidRUB AS [СуммаМотивацииRURУчетПроцента]',
        'BonusUSD AS [Остаток]','BonusRUB AS [ОстатокRUR]','AnnualUSD','AnnualRUB'))
    return f'''WITH R AS (
 SELECT {dims},{code} AS Code,{sums} FROM #share_report WHERE LTRIM(RTRIM([ТипКоэф]))=N'{kind}' GROUP BY {dims},{code}
), B AS (SELECT {base},{money} FROM #share_fact f CROSS JOIN #share_parameters cfg WHERE LTRIM(RTRIM(f.[ТипКоэф]))=N'{kind}' AND {participation} AND {scope}),
F AS (SELECT {fkeys},[Квартал] AS Code,{fact_sums(False)} FROM B GROUP BY {fkeys},[Квартал]
 UNION ALL SELECT {fkeys},5 AS Code,{fact_sums(True)} FROM B GROUP BY {fkeys}),
G AS ({gates}),
P AS (SELECT {columns('f')},f.Partner,f.Model,f.Code,f.Shipments,f.AnnualUSD,f.AnnualRUB,f.PossibleUSD,f.PossibleRUB,{paid_fields},{gap_fields}
 FROM F f JOIN R r ON {join('f','r')} AND f.Code=r.Code LEFT JOIN G g ON {join('f','g')}),
Q AS (SELECT {fkeys},{gap_sums} FROM P WHERE Code IN(1,2,3,4) GROUP BY {fkeys}),
C AS (SELECT {columns('p')},p.Partner,p.Model,p.Code,p.Shipments,p.PaidUSD,p.PaidRUB,p.AnnualUSD,p.AnnualRUB,{bonus_fields},0 AS Unallocated
 FROM P p JOIN R r ON {join('p','r')} AND p.Code=r.Code LEFT JOIN G g ON {join('p','g')}
 LEFT JOIN Q q ON {join('p','q')} AND p.Partner=q.Partner AND (p.Model=q.Model OR (p.Model IS NULL AND q.Model IS NULL))),
A AS (SELECT {dims},Code,{totals} FROM C GROUP BY {dims},Code),
QTotal AS (SELECT {dims},{expected_gap_sums} FROM R WHERE Code IN(1,2,3,4) GROUP BY {dims}),
Residual AS (SELECT {columns('r')},N'Без привязки к партнёру' AS Partner,N'—' AS Model,r.Code,0 AS Shipments,{residual},1 AS Unallocated
 FROM R r LEFT JOIN A a ON {join('r','a')} AND r.Code=a.Code LEFT JOIN G g ON {join('r','g')} LEFT JOIN QTotal q ON {join('r','q')}),
AllRows AS (SELECT {dims},Partner,Model,Code,Shipments,PaidUSD,PaidRUB,AnnualUSD,AnnualRUB,BonusUSD,BonusRUB,Unallocated FROM C
 UNION ALL SELECT {dims},Partner,Model,Code,Shipments,PaidUSD,PaidRUB,AnnualUSD,AnnualRUB,BonusUSD,BonusRUB,Unallocated FROM Residual
 WHERE ABS(PaidUSD)+ABS(PaidRUB)+ABS(BonusUSD)+ABS(BonusRUB)>0.000001)
SELECT {dims},Partner AS [Партнер],Model AS [Модель],CASE WHEN Code=5 THEN N'Год' ELSE CAST(Code AS nvarchar(1))+N' Квартал' END AS [КварталМотивации],Code,{output},Unallocated FROM AllRows'''
