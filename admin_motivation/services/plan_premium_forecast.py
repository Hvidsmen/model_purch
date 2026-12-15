"""Read SQL-materialized plan forecasts; retain a reference model for parity tests."""
from collections import defaultdict
from decimal import Decimal, InvalidOperation
import re
from django.core.exceptions import ValidationError

VERSION='plan-2025-segments-v1'
ZERO=Decimal(0)
DIMENSIONS=('Подразделение','АвторСделки','ГруппаПлановПродаж','ГруппаТоваров','Марка')
PRODUCT=('ГруппаПлановПродаж','ГруппаТоваров','Марка')
NOTE='Прогноз = сумма по K0–K4: план × доля ступени по продажам 2025 года × ставка. История: товар → подразделение → компания. Квартальная и годовая части разделены по настройкам расчёта. Факт текущего года и начисленные премии не используются. RUB — по сохранённому плановому курсу.'

HISTORY_SQL="""
WITH sales AS (
 SELECT sub.SubdivisionName AS [Подразделение],p.PlanningGroupSalesERP AS [ГруппаПлановПродаж],
 DataWH.motivation.fn_ReportGroupERP(p.PlanningGroupSalesERP,p.GroupERP) AS [ГруппаТоваров],
 DataWH.motivation.fn_ReportBrand(p.GroupERP,p.BrandName) AS [Марка],
 CASE WHEN s.DiscountMotivation>=COALESCE(sm.O4,10000) THEN 4
 WHEN s.DiscountMotivation>=COALESCE(sm.O3,10000) THEN 3
 WHEN s.DiscountMotivation>=COALESCE(sm.O2,10000) THEN 2
 WHEN s.DiscountMotivation>=COALESCE(sm.O1,10000) THEN 1 ELSE 0 END AS Segment,
 s.Price-s.AmountUSDIt_ITW+s.BallsOuterUSD AS USD
 FROM DataWH.dbo.Sales s
 JOIN DataWH.dbo.Subdivisions sub ON sub.SubdivisionKey=s.Subdivision
 JOIN DataWH.dbo.Product p ON p.ProductCode=s.ProductCode AND p.[Тип номенклатуры]=N'Товар'
 OUTER APPLY (SELECT TOP (1) m.O1,m.O2,m.O3,m.O4
 FROM DataWH.motivation.vSegmentMotivationFromTO m
 WHERE s.ClosedDealDate BETWEEN m.DateFrom AND m.DateTo
 AND s.ДаичиТипСкидкиНаДату LIKE CONCAT('%',m.TypeDiscount,'%')
 ORDER BY LEN(m.TypeDiscount) DESC,m.DateFrom DESC,m.TypeDiscount) sm
 WHERE s.ClosedDealDate>=CONVERT(date,'20250101',112)
 AND s.ClosedDealDate<CONVERT(date,'20260101',112)
 AND EXISTS(SELECT 1 FROM DataWH.dbo.Customer c WHERE c.CustomerKey=s.CustomerKey)
)
SELECT [Подразделение],[ГруппаПлановПродаж],[ГруппаТоваров],[Марка],Segment,SUM(USD) AS USD
FROM sales WHERE USD>0
GROUP BY [Подразделение],[ГруппаПлановПродаж],[ГруппаТоваров],[Марка],Segment
"""


def number(value):
    try:
        result=Decimal(str(value))
        return result if result.is_finite() else None
    except (InvalidOperation,ValueError,TypeError):return None


def plan_sql(batch,kind):
    """Read native dated plan rows before payout projections discard their rates."""
    from .pilot_formula import mask_sql
    match=re.search(r'\bINTO\s+(#plan(?:_\d+)?)\b',mask_sql(batch),re.I)
    if not match:raise ValidationError('Не найдена таблица плана для прогноза премий.')
    if kind not in ('Политики','Продажи','Директора'):raise ValidationError('Неизвестный вид прогноза.')
    fields=','.join('['+name+']' for name in (*DIMENSIONS,'Год','Квартал','ДатаЗакрытияСделки','СуммаПланUSD','VariationCalculate',*[f'K{i}' for i in range(5)]))
    return f"SELECT {fields},LTRIM(RTRIM(TypeCoeff_)) AS [ТипКоэф] FROM {match[1]} WHERE [Год]=2026 AND LTRIM(RTRIM(TypeCoeff_))=N'{kind}'"


class History:
    def __init__(self,rows):
        self.product=defaultdict(lambda:[ZERO]*5)
        self.branch=defaultdict(lambda:[ZERO]*5)
        self.company=[ZERO]*5
        self._distributions={}
        for row in rows:
            amount=number(row.get('USD'))
            try:segment=int(row['Segment'])
            except (ValueError,TypeError,KeyError):raise ValidationError('Повреждена статистика ступеней 2025 года.')
            if amount is None or segment not in range(5):raise ValidationError('Повреждена статистика ступеней 2025 года.')
            if amount<=0:continue
            branch=row.get('Подразделение');product=(branch,*(row.get(k) for k in PRODUCT))
            self.product[product][segment]+=amount;self.branch[branch][segment]+=amount;self.company[segment]+=amount

    def distribution(self,row):
        product=(row.get('Подразделение'),*(row.get(k) for k in PRODUCT))
        if product in self._distributions:return self._distributions[product]
        for scope,amounts in [('Товар',self.product.get(product,[])),('Подразделение',self.branch.get(product[0],[])),('Компания',self.company)]:
            total=sum(amounts,ZERO)
            if total>0:
                weights=[amount/total for amount in amounts]
                first=next(i for i,v in enumerate(amounts) if v>0)
                weights[first]=Decimal(1)-sum((v for i,v in enumerate(weights) if i!=first),ZERO)
                self._distributions[product]=(tuple(weights),scope)
                return self._distributions[product]
        self._distributions[product]=(None,'Нет статистики 2025 года')
        return self._distributions[product]


def estimate(row,history,quarter_share,year_share,fx=Decimal(1),*,audit=True):
    plan=number(row.get('СуммаПланUSD'));weights,scope=history.distribution(row)
    result={**row,'forecast_scope':scope,'quarter':None,'annual':None,'forecast_parts':[]}
    if plan is None or fx is None or fx<=0:return result
    if plan==0:return {**result,'quarter':ZERO,'annual':ZERO}
    if weights is None:return result
    amounts=[plan*w for w in weights]
    first=next(i for i,w in enumerate(weights) if w>0)
    amounts[first]=plan-sum((v for i,v in enumerate(amounts) if i!=first),ZERO)
    premiums=[];valid=True
    for i,(amount,weight) in enumerate(zip(amounts,weights)):
        rate=number(row.get(f'K{i}'))
        if weight and (rate is None or rate<0):
            premium=None;valid=False
        else:premium=amount*(rate or ZERO)
        premiums.append(premium)
        if audit:result['forecast_parts'].append({'step':f'K{i}','weight':weight,'plan':amount,'rate':rate,'premium_usd':premium})
    if not valid:return result
    premium=sum(premiums,ZERO)*fx
    return {**result,'quarter':premium*quarter_share,'annual':premium*year_share}


def minimum_estimate(row,quarter_share,year_share,fx=Decimal(1)):
    """Plan times the lowest frozen K0–K4, including zero; no sales history."""
    plan=number(row.get('СуммаПланUSD'))
    rates=[number(row.get(f'K{i}')) for i in range(5)]
    value=None
    if plan is not None and plan>=0 and fx is not None and fx>0 and all(r is not None and r>=0 for r in rates):
        value=plan*min(rates)*fx
    return {**row,'quarter':None if value is None else value*quarter_share,
            'annual':None if value is None else value*year_share}


def _load(run,query,periods,kinds,*,audit=True,minimum_only=False):
    """Read immutable forecast snapshots only; no live DWH/coefficients on GET."""
    from .shareholder_reports import matcher,KINDS
    from .shareholder_regions import enabled,REGIONS
    if run.metadata.get('plan_forecast_version')!=VERSION:return []
    from .sql_plan_forecast import VERSION as SQL_VERSION
    materialized=run.metadata.get('forecast_materialized_version')==SQL_VERSION
    if not minimum_only and not materialized:return []
    quarter_share=number(run.configuration['quarter_share'])/100
    year_share=number(run.configuration['year_share'])/100
    fx=Decimal(1) if query.get('currency','USD')=='USD' else number(run.configuration.get('forecast_usd_rub'))
    search=query.get('search','').strip().casefold();result=[]
    matching=matcher(query)
    from .report_read_models import ready,records as indexed
    def source(kind):
        dataset='forecast_plan_'+KINDS[kind]
        if ready(run):yield from indexed(run,dataset,query)
        else:
            for chunk in run.chunks.filter(dataset=dataset).only('mode','payload').order_by('mode','sequence'):
                for row in chunk.payload:yield chunk.mode,row
    for kind in kinds:
        for source_mode,row in source(kind):
            from .shareholder_scope import permits
            if not permits(row,kind=kind,run=run):continue
            if not matching(row) or search and search not in str(row.get('АвторСделки') or '').casefold():continue
            item=None
            for code in periods:
                if code!='5' and str(row['Квартал'])!=code:continue
                mode='separate' if run.scenario=='separate' and code in ('1','2','3') else 'combined'
                if enabled(run) and row.get('Подразделение') in REGIONS:mode='combined'
                if source_mode!=mode:continue
                if item is None and materialized:
                    prefix='Minimum' if minimum_only else 'Forecast'
                    currency=query.get('currency','USD')
                    item={**row,'quarter':number(row.get(prefix+'Quarter'+currency)),
                          'annual':number(row.get(prefix+'Annual'+currency)),'forecast_parts':[]}
                    if audit and not minimum_only:
                        item['forecast_parts']=[{'step':f'K{i}','weight':number(row.get(f'ForecastWeight{i}')),
                            'plan':number(row.get(f'ForecastPlan{i}USD')),'rate':number(row.get(f'K{i}')),
                            'premium_usd':number(row.get(f'ForecastPremium{i}USD'))} for i in range(5)]
                if item is None and minimum_only:
                    item=minimum_estimate(row,quarter_share,year_share,fx)
                result.append({**item,'kind':kind,'code':code,'quarter':ZERO if code=='5' else item['quarter']})
    return result


def load_minimum(run,query,periods,kinds,*,cache_result=False,compact=False):
    return _cached_load(run,query,periods,kinds,audit=False,cache_result=cache_result,minimum_only=True,compact=compact)


def load(run,query,periods,kinds,*,audit=True,cache_result=False):
    return _cached_load(run,query,periods,kinds,audit=audit,cache_result=cache_result)


def _cached_load(run,query,periods,kinds,*,audit=True,cache_result=False,minimum_only=False,compact=False):
    """Cache only immutable plan estimates, never live CEO/KPI/distribution data."""
    def build():
        if minimum_only and compact:
            from .report_metrics import minimum
            prepared = minimum(run, query, periods, kinds)
            if prepared is not None:
                return prepared
        rows=_load(run,query,periods,kinds,audit=audit,minimum_only=minimum_only)
        return compact_minimum(rows) if minimum_only and compact else rows
    if not cache_result or not run.completed_at or run.state!='completed':
        return build()
    import hashlib,json,pickle
    from django.core.cache import cache
    from .shareholder_scope import current
    scope=current.get()
    inputs={key:run.configuration.get(key) for key in ('quarter_share','year_share','forecast_usd_rub','regional_rule')}
    identity=[str(run.pk),run.completed_at.isoformat(),run.scenario,inputs,run.metadata.get('plan_forecast_version'),run.metadata.get('forecast_materialized_version'),
              sorted((key,query.getlist(key)) for key in ('subdivision','author','planning','goods','brand','search','currency')),
              list(periods),list(kinds),audit,minimum_only,compact,scope.cache_identity() if scope else 'unrestricted']
    key='report-plan-v2:'+hashlib.sha256(json.dumps(identity,sort_keys=True,default=str).encode()).hexdigest()
    saved=cache.get(key)
    if saved is not None:return saved
    result=build()
    if len(pickle.dumps(result))<=262144:cache.set(key,result,600)
    return result


def compact_minimum(rows):
    """Team summaries need one minimum per employee/kind/period, not dated products."""
    groups={}
    for row in rows:
        fields=('Подразделение','АвторСделки','kind','code')
        key=tuple(row.get(field) for field in fields)
        item=groups.setdefault(key,{**dict(zip(fields,key)),'quarter':ZERO,'annual':ZERO})
        for field in ('quarter','annual'):
            value=row.get(field)
            item[field]=item[field]+value if item[field] is not None and value is not None else None
    return list(groups.values())


def empty_plan_known(ledger,kind):
    return (ledger.get('plan_forecast_available') and kind in ('Политики','Продажи','Директора')
            and (ledger.get('currency')=='USD' or (number(ledger.get('forecast_usd_rub')) or ZERO)>0))


def excel_sheet(book,rows):
    """Explain each plan distribution, including the fallback used, without formulas."""
    if not rows:return
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.styles import Alignment,Font,PatternFill
    from openpyxl.utils import get_column_letter
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    sheet=book.create_sheet('Прогноз от плана');sheet.freeze_panes='F2';sheet.sheet_view.showGridLines=False
    headers=['Подразделение','Сотрудник','Вид премии','Период','Дата плана','Группа планов','Группа товаров','Бренд','История 2025','Ступень','Доля ступени','План ступени, USD','Ставка','Премия до разделения, USD']
    def append(values,header=False):
        cells=[]
        for i,value in enumerate(values):
            cell=WriteOnlyCell(sheet,value=ILLEGAL_CHARACTERS_RE.sub('',value)[:32767] if isinstance(value,str) else value)
            if isinstance(value,str):cell.data_type='s'
            cell.font=Font(name='Arial',size=10,color='FFFFFF' if header else '243650',bold=header)
            cell.fill=PatternFill('solid',fgColor='243650' if header else 'F7F8FC')
            cell.alignment=Alignment(vertical='top',wrap_text=True)
            if not header and i in (10,12):cell.number_format='0.00%'
            elif not header and i in (11,13):cell.number_format='#,##0.00'
            cells.append(cell)
        sheet.append(cells)
    for i in range(1,15):sheet.column_dimensions[get_column_letter(i)].width=22 if i!=2 else 34
    append(headers,True)
    count=1
    for row in rows:
        for part in row.get('forecast_parts') or [{}]:
            append([row.get('Подразделение'),row.get('АвторСделки'),row['kind'],'Год' if row['code']=='5' else row['code']+' квартал',row.get('ДатаЗакрытияСделки'),
                    *[row.get(k) for k in PRODUCT],row['forecast_scope'],part.get('step'),part.get('weight'),part.get('plan'),part.get('rate'),part.get('premium_usd')]);count+=1
    sheet.auto_filter.ref='A1:N'+str(count)
