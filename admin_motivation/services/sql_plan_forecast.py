"""Materialize forecasts in the worker's SQL session, never on report GET."""
from decimal import Decimal
from .plan_premium_forecast import HISTORY_SQL,plan_sql,DIMENSIONS

VERSION='sql-plan-forecast-v1'
HISTORY_TABLE='#share_forecast_history'


def prepare_history():
    sql=HISTORY_SQL.replace('AS USD\nFROM sales WHERE USD>0','AS USD\nINTO '+HISTORY_TABLE+' FROM sales WHERE USD>0')
    return "SET NOCOUNT ON; IF OBJECT_ID('tempdb.."+HISTORY_TABLE+"') IS NOT NULL DROP TABLE "+HISTORY_TABLE+";\n"+sql


def projection(batch,kind,mode,fx):
    if mode not in ('combined','separate'):raise ValueError('Unknown forecast mode')
    branch="CASE WHEN [Подразделение]=N'ТЕРМОТРЕЙД' THEN N'Д-Москва' ELSE [Подразделение] END" if mode=='combined' else '[Подразделение]'
    dims=['[Подразделение]','[ГруппаПлановПродаж]','[ГруппаТоваров]','[Марка]']
    sums=','.join(f'SUM(CASE WHEN Segment={i} THEN USD ELSE 0 END) AS A{i}' for i in range(5))+',SUM(USD) AS T'
    joins=' AND '.join(f'(p.{d}=hp.{d} OR (p.{d} IS NULL AND hp.{d} IS NULL))' for d in dims)
    chosen=','.join(f'CASE WHEN hp.T>0 THEN hp.A{i} WHEN hb.T>0 THEN hb.A{i} ELSE hc.A{i} END AS A{i}' for i in range(5))
    weights=','.join(f'CASE WHEN T>0 THEN A{i}*1.0/T ELSE NULL END AS W{i}' for i in range(5))
    parts=','.join(f'CASE WHEN W{i}=0 THEN 0 ELSE [СуммаПланUSD]*W{i}*K{i} END AS P{i}' for i in range(5))
    valid=' AND '.join(f'(W{i}=0 OR (K{i} IS NOT NULL AND K{i}>=0))' for i in range(5))
    base=f"CASE WHEN [СуммаПланUSD]=0 THEN 0 WHEN [СуммаПланUSD] IS NOT NULL AND T>0 AND {valid} THEN "+'+'.join(f'P{i}' for i in range(5))+' ELSE NULL END'
    rates_valid=' AND '.join(f'K{i} IS NOT NULL AND K{i}>=0' for i in range(5))
    minimum='(SELECT MIN(rate) FROM ('+' UNION ALL '.join(f'SELECT K{i} AS rate' for i in range(5))+') rates)'
    minbase=f'CASE WHEN [СуммаПланUSD]>=0 AND {rates_valid} THEN [СуммаПланUSD]*{minimum} ELSE NULL END'
    value=Decimal(str(fx)) if fx is not None else None
    rub=format(value,'f') if value is not None and value.is_finite() and value>0 else 'NULL'
    audit=','.join(f'W{i} AS ForecastWeight{i},[СуммаПланUSD]*W{i} AS ForecastPlan{i}USD,P{i} AS ForecastPremium{i}USD' for i in range(5))
    money=','.join(f'{basefield}*cfg.{share}'+('' if currency=='USD' else f'*({rub})')+f' AS {prefix}{part}{currency}'
        for prefix,basefield in [('Forecast','ForecastBaseUSD'),('Minimum','MinimumBaseUSD')]
        for part,share in [('Quarter','QuarterShare'),('Annual','YearShare')]
        for currency in ('USD','RUB'))
    output=','.join('amounts.['+field+']' for field in (*DIMENSIONS,'Год','Квартал','ДатаЗакрытияСделки','СуммаПланUSD','VariationCalculate',*[f'K{i}' for i in range(5)],'ТипКоэф','forecast_scope'))
    return f'''WITH history AS (
 SELECT {branch} AS [Подразделение],[ГруппаПлановПродаж],[ГруппаТоваров],[Марка],Segment,USD FROM {HISTORY_TABLE} WHERE USD>0
), hp AS (SELECT {','.join(dims)},{sums} FROM history GROUP BY {','.join(dims)}),
hb AS (SELECT [Подразделение],{sums} FROM history GROUP BY [Подразделение]),
hc AS (SELECT {sums} FROM history),
plans AS ({plan_sql(batch,kind)}),
chosen AS (SELECT p.*,{chosen},CASE WHEN hp.T>0 THEN hp.T WHEN hb.T>0 THEN hb.T ELSE hc.T END AS T,
 CASE WHEN hp.T>0 THEN N'Товар' WHEN hb.T>0 THEN N'Подразделение' WHEN hc.T>0 THEN N'Компания' ELSE N'Нет статистики 2025 года' END AS forecast_scope
 FROM plans p LEFT JOIN hp ON {joins} LEFT JOIN hb ON p.[Подразделение]=hb.[Подразделение] CROSS JOIN hc),
weighted AS (SELECT chosen.*,{weights} FROM chosen),
parts AS (SELECT weighted.*,{parts} FROM weighted),
amounts AS (SELECT parts.*,{base} AS ForecastBaseUSD,{minbase} AS MinimumBaseUSD FROM parts)
SELECT {output},{audit},{money} FROM amounts CROSS JOIN #share_parameters cfg'''
