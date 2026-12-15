"""Publish employee/period facts from immutable, versioned 2026 product rows."""
from collections import defaultdict
from copy import copy
from decimal import Decimal, Inexact, localcontext, DecimalException
from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.http import QueryDict
from ..models import ShareholderPeriodRead, ShareholderPremiumRead
from . import report_metrics, report_read_models, shareholder_original_rules
from .reports_next import period_code
from .shareholder_scope import TAGS, current, permits
from .report_evidence import consumed

VERSION = 'period-payments-v1'
ZERO = Decimal(0)
EXTRA = {'bonus_usd':'Остаток', 'bonus_rub':'ОстатокRUR',
         'potential_usd':'PotentialCatchupUSD', 'potential_rub':'PotentialCatchupRUB'}
MONEY = {**{k:v for k,v in report_metrics.PREMIUM.items() if k.startswith(('paid_', 'possible_'))}, **EXTRA}
QUARTER = {'quarter_plan':'СуммаПланUSDКвартал','quarter_fact':'СуммаОтгрузокUSDКвартал'}


def supported(run):
    return (connection.vendor == 'microsoft' and run.scenario == 'combined'
            and shareholder_original_rules.enabled(run))


def ready(run, tag=None):
    if not report_read_models.ready(run) or run.metadata.get('period_facts_version') != VERSION:
        return False
    if tag is None:
        return any(run.metadata.get('period_facts_counts', {}).values())
    return tag not in run.metadata.get('period_product_fallback', [])


def frozen_products(run, tag):
    return (report_read_models.ready(run) and run.metadata.get('period_facts_version') == VERSION
            and tag in run.metadata.get('period_product_fallback', []))


def source(run, dataset):
    # Close each cursor before inserting projections on connections without MARS.
    rows = run.chunks.filter(mode='combined',dataset=dataset).order_by('sequence')
    last = -1
    while True:
        page = list(rows.filter(sequence__gt=last)[:16])
        if not page:
            break
        yield from page
        last = page[-1].sequence


def inputs(run, dataset):
    return [row for chunk in source(run,dataset) for row in chunk.payload]


def key(row):
    return (row.get('Подразделение'),row.get('АвторСделки'),int(row['Год']),row['КварталМотивации'])


def totals(rows, result=None):
    if result is None:
        result = {}
    # SQL decimal(38,18) sums can exceed Python's default 28 significant digits.
    with localcontext() as ctx:
        ctx.prec = 80
        ctx.traps[Inexact] = True
        try:
            for row in rows:
                identity = key(row)
                if identity not in result:
                    result[identity] = dict.fromkeys(MONEY, ZERO)
                amounts = result[identity]
                for field,label in MONEY.items():
                    amount = Decimal(str(row.get(label) or 0))
                    if not amount.is_finite():
                        raise ValidationError('Некорректная сумма премии USD/RUB.')
                    amounts[field] += amount
        except DecimalException as exc:
            raise ValidationError('Не удалось точно сложить суммы премии USD/RUB.') from exc
    return result


def check(actual, expected):
    if actual != expected:
        raise ValidationError('Сверка отчётных сумм USD/RUB не пройдена. Новый расчёт не опубликован.')


def sql_totals(run, tag, expected):
    # The same SQL GROUP BY is used for filtered product reports. Compare each
    # employee separately so opposite discrepancies cannot cancel each other.
    dataset = 'report_'+tag
    args = (run, dataset, QueryDict(), MONEY, ('year_key','period_label'))
    groups = report_metrics.grouped(*args)
    partial = groups is None
    if partial:
        # A rejected projection can be caused by a plan, formula or dimension
        # as well as money. Read only those exceptions from persisted JSON.
        groups = report_metrics.grouped(*args, ready_only=True)
        if groups is None:
            raise ValidationError('Не удалось проверить подготовленные суммы USD/RUB.')
    values = {}
    for group in groups:
        identity = (group['Подразделение'],group['АвторСделки'],group['year_key'],group['period_label'])
        values[identity] = {field:group[label] or ZERO for field,label in MONEY.items()}
    if partial:
        exceptions = report_read_models.queryset(run, dataset).exclude(metrics_ready=True)
        totals(exceptions.order_by().values_list('payload', flat=True).iterator(chunk_size=500), values)
    check(values,expected)
    return values


RATE_GROUPS = {'RAC':'rac', 'VRF':'vrf', 'PROF':'prof', 'Остальное':'other'}


def rate_inputs(rows):
    from .today_average_rates import group, number
    values = {name:[ZERO,ZERO] for name in RATE_GROUPS}
    for row in rows:
        item = values[group(row.get('ГруппаПлановПродаж'))]
        for i in range(5):
            weight = number(row.get(f'K{i}Weight'))
            if not weight:
                continue
            numerator = number(row.get(f'K{i}WeightedSum'))
            if numerator is None:
                item[0] = None
            elif item[0] is not None:
                item[0] += numerator
                item[1] += weight
    return {prefix+'_'+field:values[name][i] for name,prefix in RATE_GROUPS.items()
            for i,field in enumerate(('numerator','weight'))}


def personal_inputs(rows):
    result = {}
    for key, label in QUARTER.items():
        values = [row.get(label) for row in rows]
        result[key.replace('quarter','personal')] = (None if None in values else
                                                    sum((Decimal(str(v)) for v in values),ZERO))
    return result


def period_facts(run, tag, rows, amounts):
    from .shareholder_reports import filtered_performance
    from .report_basis import archive_inputs, performance
    from .motivation_performance import presentation_rows, DEPARTMENT
    from .detail_summary_breakdown import catchup_by_author
    from .zero_premium_reasons import Reasons
    from .shareholder_runner import serial
    kind = TAGS[tag]
    codes = [*map(str,run.quarters),'5']
    branch = performance(inputs(run,'basis_'+tag),kind,codes,original_rules=True)
    dept = presentation_rows(inputs(run,'dept_'+tag),DEPARTMENT)
    reasons = {c:Reasons(run,kind,rows,rows,dept,branch,c) for c in ('USD','RUB')}
    splits = {c:catchup_by_author(rows,c) for c in reasons}
    by_person = defaultdict(list)
    for row in rows:
        by_person[key(row)[:3]].append(row)
    for (sub,author,year), items in by_person.items():
        # De-duplicate overlapping formula windows at the original product grain.
        quarters = {str(r['Code']):r for r in archive_inputs(items)[0]}
        for label in dict.fromkeys(r['КварталМотивации'] for r in items):
            code = period_code(label)
            subset = [r for r in items if r['КварталМотивации']==label]
            details = {'windows':filtered_performance(subset,[]),
                       'global':any(r.get('VariationCalculate')=='Подразделение(Глобально)' for r in subset)}
            for currency, reason in reasons.items():
                identity = (sub or '—',author or '—')
                messages = reason.get(*identity,year,code,ZERO)
                details[currency] = dict(messages=messages, failures=reason.failures_for(*identity,year,code),
                                         quarters=splits[currency].get(identity) if code=='5' else None)
            q = quarters.get(code,{})
            yield ShareholderPeriodRead(calculation=run,dataset='period_'+tag,mode='combined',
                subdivision=sub,author=author,year_key=year,period=code,period_label=label,
                quarter_plan=q.get('PlanUSD'),quarter_fact=q.get('FactUSD'),
                **personal_inputs(subset),**rate_inputs(subset),
                **amounts[sub,author,year,label],explanation=serial(details))


def fits_period(value):
    if value is None:
        return True
    amount = Decimal(str(value))
    if not amount.is_finite():
        raise ValidationError('Некорректное значение в итогах периода.')
    with localcontext() as ctx:
        ctx.prec = 38
        return amount.adjusted() < 20 and amount == amount.quantize(Decimal('1e-18'))


def preserve_inputs(fact):
    # Nullable, non-payment measures can retain extra digits in the same
    # period record. Do not let the database silently round them.
    for field in fact._meta.concrete_fields:
        if getattr(field, 'decimal_places', None) != 18 or not field.null:
            continue
        value = getattr(fact, field.name)
        if not fits_period(value):
            fact.explanation.setdefault('exact_inputs', {})[field.name] = str(value)
            setattr(fact, field.name, None)


def publish_kind(run, tag):
    from .shareholder_runner import serial
    dataset = 'report_'+tag
    source_rows = inputs(run,dataset)
    if not source_rows:
        return 0
    attached = shareholder_original_rules.attach(source_rows,inputs(run,'eligibility_'+tag),curator=tag=='cur')
    del source_rows
    # Store only in the read projection. Never change the audit snapshot.
    offset = 0
    for chunk in source(run,dataset):
        size = len(chunk.payload)
        chunk.payload = serial(attached[offset:offset+size])
        report_read_models.write(chunk, enriched=True, run=run)
        offset += size
    check(offset,len(attached))
    check(ShareholderPremiumRead.objects.filter(calculation=run,dataset=dataset).count(),offset)
    expected = totals(attached)
    amounts = sql_totals(run,tag,expected)
    # Never approximate a monetary total. If the period table cannot hold it,
    # retain the already reconciled product rows for this role only.
    if (any(not fits_period(value) for row in amounts.values() for value in row.values())
            or any(r.get('_source_subdivision') or r.get('_closing_multiplier_applied')
                   or (not r.get('АвторСделки') and r.get('ScopeAuthor'))
                   or len(r['КварталМотивации']) > 64 for r in attached)):
        return None
    facts = list(period_facts(run,tag,attached,amounts))
    for fact in facts:
        preserve_inputs(fact)
    if run.metadata.get('manager_correction_mode') == 'period-unified-v1':
        from .published_payments import adjust
        adjust(facts)
    ShareholderPeriodRead.objects.bulk_create(facts,batch_size=100)
    saved = ShareholderPeriodRead.objects.filter(calculation=run,dataset='period_'+tag)
    actual = {(r.subdivision,r.author,r.year_key,r.period_label):{k:getattr(r,k) for k in MONEY}
              for r in saved.iterator(chunk_size=500)}
    check(len(facts),len(actual))
    check(actual,expected)
    return len(facts)


@transaction.atomic
def publish(run, metadata):
    if current.get() is not None:
        raise ValidationError('Нельзя публиковать расчёт с пользовательским фильтром.')
    frozen = copy(run)
    frozen.metadata = dict(metadata)
    ShareholderPeriodRead.objects.filter(calculation=run).delete()
    counts = {tag:publish_kind(frozen,tag) for tag in TAGS}
    expected = getattr(run,'_read_counts',{})
    if expected:
        from django.db.models import Count
        actual = {}
        for model in {report_read_models.model_for(dataset) for dataset in expected}:
            actual.update(model.objects.filter(calculation=run).values_list('dataset').annotate(n=Count('pk')))
        check(actual,expected)
    fallback = [tag for tag, count in counts.items() if count is None]
    for tag in fallback:
        counts[tag] = 0
    if not fallback and not sum(counts.values()):
        raise ValidationError('Нет строк для публикации отчётных итогов.')
    return {'period_facts_version':VERSION,'period_facts_counts':counts,'verified_read_counts':expected,
            'period_product_fallback':fallback}


def read(run, tag, query):
    rows = report_read_models.queryset(run,'period_'+tag,query)
    if not run.metadata['period_facts_counts'].get(tag):
        return []
    result = []
    for record in rows.order_by('pk').iterator(chunk_size=500):
        item = {'Подразделение':record.subdivision,'АвторСделки':record.author,'Год':record.year_key,
                'КварталМотивации':record.period_label,'ТипКоэф':TAGS[tag]}
        if not permits(item,'period_'+tag,run=run):
            continue
        for name, value in record.explanation.get('exact_inputs', {}).items():
            field = record._meta.get_field(name)
            if field.null and getattr(field, 'decimal_places', None) == 18:
                setattr(record, name, Decimal(value))
        item.update({label:getattr(record,field) for field,label in {**MONEY,**QUARTER}.items()})
        item['_shareholder_original_rules'] = True
        item['_period_info'] = record.explanation
        item['_personal_inputs'] = {'СуммаПланUSDКвартал':record.personal_plan,
                                   'СуммаОтгрузокUSDКвартал':record.personal_fact}
        item['_rates'] = {name:(getattr(record,prefix+'_numerator'),getattr(record,prefix+'_weight'))
                          for name,prefix in RATE_GROUPS.items()}
        if record.closing_factor is not None:
            item['_adjusted_amounts'] = (record.closing_factor, {
                label:getattr(record,'adjusted_'+field) for field,label in MONEY.items()})
        for c in ('USD','RUB'):
            item['CatchupQuarters'+c] = record.explanation[c]['quarters']
        result.append(item)
    if result:
        consumed(ShareholderPeriodRead)
    return result


def windows(filtered, stored):
    result, global_keys = [], set()
    for row in filtered:
        info = row['_period_info']
        if info['global']:
            global_keys.add((row['Подразделение'],str(row['Год']),row['КварталМотивации']))
        for entry in info['windows']:
            result.append(dict(entry,Plan_=Decimal(entry['Plan_']),Fact_=Decimal(entry['Fact_'])))
    if global_keys:
        result.extend(r for r in stored if r.get('VariationCalculate')=='Подразделение(Глобально)'
                      and (r['Подразделение'],str(r['Год']),r['КварталМотивации']) in global_keys)
    return result


class PreparedReasons:
    def __init__(self, rows, currency):
        self.items = {(r.get('Подразделение') or '—',r.get('АвторСделки') or '—',str(r['Год']),
                       period_code(r['КварталМотивации'])):r['_period_info'][currency] for r in rows}
        self.failed = {}

    def get(self, branch, author, year, code, paid):
        k = branch,author,str(year),code
        if paid or k not in self.items:
            return []
        item = self.items[k]
        self.failed[k] = [{key:Decimal(v) if key in ('remaining','plan','fact','threshold') and v is not None else v
                           for key,v in failure.items()} for failure in item['failures']]
        return item['messages']

    def failures_for(self, branch, author, year, code):
        return self.failed.get((branch,author,str(year),code),[])
