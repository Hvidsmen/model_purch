"""Fixed point inputs for SQL Server. Old runs retain their exact archive path."""
from decimal import Decimal, InvalidOperation, localcontext
from django.db import connection
from .deal_partners import AMOUNTS
from .report_evidence import consumed
from .. import models
from django.db.models import Count, Sum, F, Func, IntegerField, Q
from .sqlserver_collation import BinaryText

VERSION = 'sql-metrics-v1'
PREMIUM = {
    'paid_usd': 'СуммаМотивацииUSDУчетПроцента', 'paid_rub': 'СуммаМотивацииRURУчетПроцента',
    'possible_usd': 'СуммаМотивацииUSD', 'possible_rub': 'СуммаМотивацииRUR',
    'quarter_plan': 'СуммаПланUSDКвартал', 'quarter_fact': 'СуммаОтгрузокUSDКвартал',
    'plan_usd': 'СуммаПланUSD', 'fact_usd': 'СуммаОтгрузокUSD',
}
ANNUAL = {'annual_usd': 'AnnualUSD', 'annual_rub': 'AnnualRUB'}
MINIMUM = {'minimum_'+code+'_'+currency.lower(): 'Minimum'+part+currency
           for code, part in [('q', 'Quarter'), ('y', 'Annual')] for currency in ('USD', 'RUB')}


def project(dataset, row):
    """Never silently round an archive value. NULL readiness forces the old reader."""
    if dataset.startswith('report_'):
        fields = PREMIUM
        values = {'formula': row.get('VariationCalculate'), 'period_label': row.get('КварталМотивации')}
    elif dataset.startswith('deals_'):
        fields = AMOUNTS
        values = {'deal_number': str(row.get('Номер') or ''), 'deal_model': str(row.get('Модель') or '')}
        if any(len(v) > 255 for v in values.values()):
            return {}
    elif dataset.startswith('annual_'):
        fields = ANNUAL
        values = {'kind_key': row.get('ТипКоэф')}
    elif dataset.startswith('forecast_plan_'):
        fields, values = MINIMUM, {}
    else:
        return {}
    if (row.get('_source_subdivision') or row.get('_closing_multiplier_applied')
            or (not row.get('АвторСделки') and row.get('ScopeAuthor'))):
        return {}
    try:
        if fields is PREMIUM or fields is ANNUAL:
            year = row.get('Год')
            if year is not None and (not str(year).isdigit() or len(str(year)) != 4):
                return {}
            values['year_key'] = int(year) if year is not None else None
        if fields is PREMIUM and row.get('_shareholder_original_rules'):
            from .published_periods import EXTRA
            fields = {**fields, **EXTRA}
        for key, name in fields.items():
            value = row.get(name)
            if value is None:
                continue
            amount = Decimal(str(value))
            if not amount.is_finite() or amount.adjusted() >= 20:
                return {}
            if amount.as_tuple().exponent < -18:
                with localcontext() as ctx:
                    ctx.prec = 38
                    stored = amount.quantize(Decimal('1e-18'))
                if stored != amount:
                    return {}
                amount = stored
            values[key] = amount
    except (InvalidOperation, ValueError):
        return {}
    if any(len(str(values.get(key) or '')) > limit for key, limit in
           [('formula', 255), ('kind_key', 64), ('period_label', 64)]):
        return {}
    return dict(values, metrics_ready=True)


def active(run):
    # SQLite uses floating point for SUM. Keep the Decimal reference path there.
    from .report_read_models import ready
    return (connection.vendor == 'microsoft' and ready(run)
            and run.metadata.get('report_metrics_version') == VERSION)


def compact_inputs(run, dataset, query):
    """Only fields needed for thresholds, rule explanations and product selection."""
    from .report_read_models import queryset, FIELDS
    from .shareholder_scope import permits, TAGS
    mapping = {**PREMIUM, **FIELDS, 'year_key': 'Год', 'formula': 'VariationCalculate',
               'period_label': 'КварталМотивации'}
    result = []
    rows = queryset(run, dataset, query, products=False).order_by('sequence', 'position')
    for item in rows.values('metrics_ready', *mapping).iterator(chunk_size=1000):
        if not item['metrics_ready']:
            return None
        row = {label: item[key] for key, label in mapping.items()}
        row['ТипКоэф'] = TAGS[dataset.rsplit('_', 1)[1]]
        if permits(row, dataset, run=run):
            result.append(row)
    if result:
        consumed(rows.model)
    return result


def grouped(run, dataset, query, fields, extra=(), periods=None, annual=False, *, ready_only=False):
    """Keep distinct identities even on case-insensitive, space-padded SQL collations."""
    from .report_read_models import queryset, FIELDS
    from .shareholder_scope import permits
    from .shareholder_reports import matcher
    rows = queryset(run, dataset, query, periods=periods)
    if ready_only:
        rows = rows.filter(metrics_ready=True)
    keys = ['subdivision', 'author', *extra]
    if not annual:
        keys.append('period')
    for key in ('planning', 'goods', 'brand'):
        if query.getlist(key):
            keys.append(key)
    rows, keys = strict_groups(rows, keys)
    aggregates = {'n': Count('pk'), 'prepared': Count('pk', filter=Q(metrics_ready=True))}
    for key in fields:
        aggregates['total_'+key] = Sum(key)
        if key in MINIMUM:
            aggregates['known_'+key] = Count(key)
    matches = matcher(query)
    search = query.get('search', '').strip().casefold()
    result = []
    for group in rows.order_by().values(*keys).annotate(**aggregates):
        if group['prepared'] != group['n']:
            return None
        row = {label: group[key] for key, label in FIELDS.items() if key in group}
        if not permits(row, dataset, run=run) or not matches(row):
            continue
        if fields is not ANNUAL and search and search not in str(group['author'] or '').casefold():
            continue
        for key, label in fields.items():
            row[label] = group['total_'+key]
            if key in MINIMUM and group['known_'+key] != group['n']:
                row[label] = None
        row.update({key: group[key] for key in extra})
        row['code'] = '5' if annual else group['period']
        result.append(row)
    return result


def minimum(run, query, periods, kinds):
    from .shareholder_reports import KINDS
    from .plan_premium_forecast import VERSION as PLAN_VERSION, compact_minimum
    from .sql_plan_forecast import VERSION as SQL_VERSION
    if (not active(run) or run.scenario != 'combined'
            or run.metadata.get('plan_forecast_version') != PLAN_VERSION
            or run.metadata.get('forecast_materialized_version') != SQL_VERSION):
        return None
    currency = query.get('currency', 'USD').lower()
    if currency not in ('usd', 'rub'):
        return None
    fields = {'minimum_q_'+currency: 'quarter', 'minimum_y_'+currency: 'annual'}
    result = []
    for kind in kinds:
        dataset = 'forecast_plan_'+KINDS[kind]
        for annual in (False, True):
            codes = [p for p in periods if (p == '5') == annual]
            if not codes:
                continue
            part = grouped(run, dataset, query, fields, periods=None if annual else codes, annual=annual)
            if part is None:
                return None
            for row in part:
                row['kind'] = kind
                if annual:
                    row['quarter'] = Decimal(0)
            result.extend(part)
    if result:
        consumed(models.ShareholderForecastRead, aggregate=True)
    return compact_minimum(result)


def annual_rows(run, dataset, query):
    rows = grouped(run, dataset, query, ANNUAL, ('year_key', 'kind_key'))
    if rows is not None:
        for row in rows:
            row['Квартал'] = row.pop('code')
            row['Год'] = row.pop('year_key')
            row['ТипКоэф'] = row.pop('kind_key')
    if rows:
        consumed(models.ShareholderAnnualRead, aggregate=True)
    return rows


def payments(run, dataset, query, periods, kind, currency, filtered, multipliers, *, by_planning=False):
    """Sum frozen pay before applying the live person/period correction once."""
    fields = {k: v for k, v in PREMIUM.items() if k in
              ('paid_'+currency.lower(), 'possible_'+currency.lower())}
    from .published_periods import ready as periods_ready
    prepared = periods_ready(run, dataset.rsplit('_', 1)[-1])
    remainder = 'ОстатокRUR' if currency == 'RUB' else 'Остаток'
    if prepared:
        fields['bonus_'+currency.lower()] = remainder
    extra = ('year_key', 'period_label')
    if by_planning:
        # Only published rows carry the original annual top-up per product.
        if not prepared:
            return None
        if not query.getlist('planning'):
            extra += ('planning',)
    groups = grouped(run, dataset, query, fields, extra, periods)
    if groups is None:
        return None
    # Annual top-ups depend on the exact frozen eligibility gate. Keep their
    # breakdown at product level for personal and team drill-downs.
    bonuses = {}
    def identity(row):
        return (row.get('Подразделение'), row.get('АвторСделки'), str(row.get('Год')),
                row.get('КварталМотивации'))
    for row in filtered:
        key = identity(row)
        bonuses.setdefault(key, Decimal(0))
        if not prepared and row.get('_shareholder_original_rules'):
            bonuses[key] += Decimal(str(row.get(remainder) or 0))
    for row in groups:
        row['Год'] = row.pop('year_key')
        row['КварталМотивации'] = row.pop('period_label')
        row['ТипКоэф'] = kind
    if set(map(identity, groups)) != bonuses.keys():
        return None
    if groups:
        consumed(models.ShareholderPremiumRead, aggregate=True)
    result = multipliers.apply(groups)
    for row in result:
        if not prepared:
            row[remainder] = bonuses.pop(identity(row), Decimal(0))
        row['_shareholder_original_rules'] = True
    return result


def strict_groups(rows, keys):
    if connection.vendor == 'microsoft':
        # SQL equality ignores trailing spaces even under BIN2. Group by length too.
        strict = {}
        for key in keys:
            if key != 'year_key':
                strict['exact_'+key] = BinaryText(F(key))
                strict['bytes_'+key] = Func(F(key), function='DATALENGTH', output_field=IntegerField())
        rows = rows.annotate(**strict)
        keys.extend(strict)
    return rows, keys


def deal_page(run, kind, query, rows):
    """Plain deal table. Complex sorting, partner drill-down and Excel need the full set."""
    from django.core.paginator import Paginator
    from django.db.models.functions import Coalesce
    from django.db.models import Value, CharField
    from .deal_filter_choices import COLUMNS
    from .shareholder_reports import KINDS
    from .shareholder_scope import permits
    from .shareholder_deals import decode
    from collections import defaultdict
    if (not active(run) or query.get('deal_view', 'table') != 'table'
            or query.get('export') == 'xlsx' or '_partner_rows' in query
            or any(k.startswith(('col_', 'partner_col_', '_partner_column')) for k in query)):
        return None
    dataset = 'deals_'+KINDS[kind]
    keys = ['author', 'subdivision']
    keys.extend(key for key in COLUMNS if key not in ('type', *keys) and query.getlist(key))
    groups, keys = strict_groups(rows, keys)
    totals = {'count': 0, **dict.fromkeys(AMOUNTS, Decimal(0))}
    authors = defaultdict(lambda: dict(count=0, **dict.fromkeys(AMOUNTS, Decimal(0))))
    sums = {'total_'+key: Sum(key) for key in AMOUNTS}

    def allowed(row):
        return permits(row, dataset, kind=kind, run=run) and all(
            not query.getlist(key) or row.get(column) in query.getlist(key)
            for key, column in COLUMNS.items() if key != 'type')

    for group in groups.order_by().values(*keys).annotate(n=Count('pk'), prepared=Count('metrics_ready'), **sums):
        identity = {label: group[key] for key, label in COLUMNS.items() if key in group}
        if group['n'] != group['prepared'] or not allowed(identity):
            return None
        author = authors[group['author'] or '—']
        for target in (author, totals):
            target['count'] += group['n']
            for key in AMOUNTS:
                target[key] += group['total_'+key] or Decimal(0)
    summary = [dict(values, author=name, possible=values['quarterly']+values['annual'])
               for name, values in sorted(authors.items())]
    totals['possible'] = totals['quarterly']+totals['annual']
    page = Paginator(range(totals['count']), 50).get_page(query.get('page', 1))
    offset = (page.number-1)*50
    order = []
    for field in ('deal_number', 'deal_model', 'author'):
        expr = Coalesce(field, Value(''), output_field=CharField())
        order.append(BinaryText(expr) if connection.vendor == 'microsoft' else expr)
    source = rows.order_by('-closed_date', *order, 'mode', 'sequence', 'position')
    items = list(source.values_list('payload', flat=True)[offset:offset+50])
    if not all(allowed(row) for row in items):
        return None
    if items:
        consumed(rows.model, aggregate=True)
    return dict(summary=summary, totals=totals, details=[decode(row) for row in items],
                page=page.number, pages=page.paginator.num_pages, offset=offset)
