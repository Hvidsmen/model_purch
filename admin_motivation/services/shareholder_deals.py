"""Closed-deal presentation from immutable calculation facts, never live DWH."""
from collections import defaultdict
from datetime import date
from decimal import Decimal
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from .deal_filter_choices import COLUMNS as FILTER_COLUMNS
from .deal_presentation import COLUMNS, prepare
from .reports import FILTERS, parameters
from .shareholder_reports import KINDS

VERSION = 'closed-deals-v1'


def snapshot_sql(kind):
    # Fact contains actual shipments, not the synthetic plan/payout rows in Report.
    from .motivation_exclusions import sql_allowed
    from .subdivision_scope import sql_predicate
    fields = ','.join('[' + key + ']' for key, _, _ in COLUMNS)
    return ('SELECT ' + fields + ',[ТипКоэф] FROM #share_fact '
            "WHERE LTRIM(RTRIM([ТипКоэф]))=N'" + kind + "' AND "
            + sql_predicate('[Подразделение]') + ' AND ' + sql_allowed(kind))


def records(run, kind, *, query=None, start=None, end=None):
    from .shareholder_regions import enabled, REGIONS
    regional = enabled(run)
    from .report_read_models import ready,records as indexed
    def source():
        if ready(run):yield from indexed(run,'deals_'+KINDS[kind],query,start=start,end=end)
        else:
            chunks=run.chunks.filter(dataset='deals_'+KINDS[kind])
            if run.scenario=='combined' or kind=='Кураторы':chunks=chunks.filter(mode='combined')
            for chunk in chunks.only('mode','payload').order_by('mode','sequence').iterator(chunk_size=16):
                from base.branch_aliases import observe
                for row in chunk.payload:
                    observe(row)
                    yield chunk.mode,row
    for source_mode,stored in source():
        row = dict(stored)
        closed = date.fromisoformat(str(row['ДатаЗакрытияСделки'])[:10])
        if closed > run.as_of or closed.year != 2026 or (closed.month-1)//3+1 not in run.quarters:
            continue
        mode = 'separate' if run.scenario == 'separate' and closed.month < 10 else 'combined'
        if kind == 'Кураторы' or regional and row.get('Подразделение') in REGIONS:
            mode = 'combined'
        if source_mode != mode:
            continue
        from .shareholder_scope import permits
        if not permits(row,'deals_'+KINDS[kind],kind=kind,run=run):continue
        yield decode(row)


def decode(stored):
    row = dict(stored)
    closed = date.fromisoformat(str(row['ДатаЗакрытияСделки'])[:10])
    row['ДатаЗакрытияСделки'] = closed
    if row.get('ДатаОтгрузки'):
        row['ДатаОтгрузки'] = date.fromisoformat(str(row['ДатаОтгрузки'])[:10])
    for key, _, type_ in COLUMNS:
        if type_ in ('money', 'percent', 'raw_percent') and row.get(key) is not None:
            row[key] = Decimal(str(row[key]))
    return row


def scoped_rows(run,kind,query,*,start=None,end=None):
    from .report_read_models import queryset
    from .shareholder_regions import enabled,REGIONS
    from django.db.models import Q
    rows=queryset(run,'deals_'+KINDS[kind],query,start=start,end=end)
    if run.scenario=='separate' and kind!='Кураторы':
        normal=Q(mode='separate',closed_date__month__lt=10)|Q(mode='combined',closed_date__month__gte=10)
        if enabled(run):normal=(normal & ~Q(subdivision__in=REGIONS))|Q(mode='combined',subdivision__in=REGIONS)
        rows=rows.filter(normal)
    return rows


def build(run, query, *, load=True):
    from .deal_partners import mode
    view=mode(query)
    values = parameters('deals', query)
    kind = query.get('type')
    if kind and kind not in KINDS:
        raise ValidationError('Недоступный вид мотивации.')
    selected = {key: query.getlist(key) for key in FILTER_COLUMNS}
    options = {key: set() for key in FILTER_COLUMNS}
    from .shareholder_scope import current
    allowed_kinds=current.get().kinds if current.get() else list(KINDS)
    options['type'].update(allowed_kinds)
    matched = []
    page_data = None
    from .report_read_models import ready
    if ready(run):
        if load and '_column_choices' in query:
            from .deal_column_choices_sql import column_choices
            return {'column_choices':column_choices(run,query,values)},[]
        source_kinds=[kind] if kind else allowed_kinds
        def sql_rows(source_kind,target):
            return scoped_rows(run,source_kind,target,start=values['StartDate'],end=values['EndDate'])
        for source_kind in source_kinds:
            for field in FILTER_COLUMNS:
                if field=='type' or query.get('_partner_rows')=='1' or '_column_choices' in query:continue
                target=query.copy()
                for key in list(FILTER_COLUMNS):
                    if field in ('type','subdivision') or key==field:target.pop(key,None)
                if field not in ('type','subdivision') and not (kind and query.get('subdivision')):continue
                options[field].update(sql_rows(source_kind,target).values_list(field,flat=True).distinct())
            if load and kind and query.get('subdivision'):
                from .report_metrics import deal_page
                page_data = deal_page(run, source_kind, query, sql_rows(source_kind, query))
                if page_data is not None:
                    continue
                for row in records(run,source_kind,query=query,start=values['StartDate'],end=values['EndDate']):
                    if all(not selected[key] or row.get(column) in selected[key] for key,column in FILTER_COLUMNS.items() if key!='type'):
                        matched.append(row)
    else:
        for source_kind in ([kind] if kind else allowed_kinds):
            for row in records(run, source_kind):
                if not values['StartDate'] <= row['ДатаЗакрытияСделки'] <= values['EndDate']:
                    continue
                failed = {key for key, column in FILTER_COLUMNS.items()
                          if key != 'type' and selected[key] and row.get(column) not in selected[key]}
                if '_column_choices' in query:
                    if not failed and load:matched.append(row)
                    continue
                # Primary selectors are independent of previous product/author choices.
                options['subdivision'].add(row.get('Подразделение'))
                if kind and query.get('subdivision'):
                    for key, column in FILTER_COLUMNS.items():
                        if key not in ('type', 'subdivision') and not (failed - {key}):
                            options[key].add(row.get(column))
                    if not failed and load:
                        matched.append(row)
    filters = []
    for name, _, label, _, multiple in FILTERS['deals']:
        choices = options[name] | set(selected[name])
        filters.append(dict(name=name, label=label, multiple=multiple,
                            options=[dict(value=v, selected=v in selected[name]) for v in sorted(v for v in choices if v)]))
    if page_data is not None:
        return present_page(page_data, query), filters
    if not load or not kind or not query.get('subdivision'):
        return None, filters
    if query.get('_partner_rows')=='1':
        matched=[r for r in matched if (r.get('Партнер') or '')==query.get('_partner','')]
    from .deal_column_filters import apply,choices
    if '_column_choices' in query:return dict(column_choices=choices(matched,query)),filters
    matched.sort(key=lambda r: (-r['ДатаЗакрытияСделки'].toordinal(), str(r.get('Номер') or ''),
                                str(r.get('Модель') or ''), str(r.get('АвторСделки') or '')))
    matched=apply(matched,query)
    from .deal_partners import aggregate
    from .partner_column_filters import COLUMNS as PARTNER_COLUMNS,headers
    partner_items=None
    if view=='partners' or any(key.startswith('partner_col_') for key in query) or '_partner_column_choices' in query:
        partner_items=aggregate(matched)
        if '_partner_column_choices' in query:
            return dict(column_choices=choices(partner_items,query,columns=PARTNER_COLUMNS,prefix='partner_col_',endpoint='_partner_column_choices')),filters
        partner_items=apply(partner_items,query,columns=PARTNER_COLUMNS,prefix='partner_col_')
        permitted={group['partner'] for group in partner_items}
        matched=[row for row in matched if (row.get('Партнер') or '') in permitted]
        if view=='partners' and query.get('export')=='xlsx':
            rank={group['partner']:index for index,group in enumerate(partner_items)}
            matched.sort(key=lambda row:rank[row.get('Партнер') or ''])
    amounts = {'shipments': 'СуммаОтгрузокUSD', 'quarterly': 'СуммаКвМотивацииUSD', 'annual': 'СуммаМотивацииUSDГод'}
    authors = defaultdict(lambda: dict(count=0, shipments=Decimal(0), quarterly=Decimal(0), annual=Decimal(0)))
    for row in matched:
        total = authors[row.get('АвторСделки') or '—']; total['count'] += 1
        for key, column in amounts.items():
            total[key] += row.get(column) or Decimal(0)
    summary = [dict(author=author, **total, possible=total['quarterly']+total['annual']) for author, total in sorted(authors.items())]
    totals = {key: sum((r[key] for r in summary), Decimal(0)) for key in ('count', *amounts, 'possible')}
    if view=='partners' and query.get('_partner_rows')!='1':
        from .deal_partners import paginate
        data=paginate(matched,dict(summary=summary,totals=totals),query.get('page',1),items=partner_items)
        data['partner_columns']=headers(query)
        if query.get('export')=='xlsx':data['all_details']=matched
        return prepare(data,query),filters
    page = Paginator(matched, 50).get_page(query.get('page', 1))
    data = dict(summary=summary, totals=totals, details=list(page), page=page.number,
                pages=page.paginator.num_pages, offset=(page.number-1)*50)
    if query.get('export')=='xlsx':data['all_details']=matched
    return present_page(data,query),filters


def present_page(data,query):
    result=prepare(data,query)
    selected={i:query.getlist('col_'+str(i)) for i in range(len(COLUMNS))}
    result['column_filters']=True
    for i,column in enumerate(result['columns']):
        column.update(filter_index=i,filter_active=bool(selected[i]),sort_direction=query.get('col_dir','asc') if query.get('col_sort')==str(i) else '')
    return result
