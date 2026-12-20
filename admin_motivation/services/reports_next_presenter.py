"""Presentation only: grouping never changes calculated amounts or export rows."""
from collections import defaultdict
from decimal import Decimal
import re
from urllib.parse import urlsplit
from django.http import QueryDict
from .version_thresholds import (
    PLAN_REFERENCE, below_threshold, highlight_low_plan, period_value, plan_highlight_threshold,
)

ZERO = Decimal(0)


def display_period(value):
    # Legacy source keys retain their historical spelling; current report headings
    # name the premium period without implying a cumulative I-IV payout window.
    return re.sub(r'4\s*Квартал\s*\(\s*1\s*[-–—]\s*4\s*кв\.?\s*\)', '4 квартал', str(value), flags=re.IGNORECASE)


def present(kind, data, ledger=None, period='all'):
    result = {'people': 0, 'branches': 0, 'total': ZERO, 'base': ZERO, 'bonus': ZERO,
              'unallocated': ZERO, 'employees': [], 'period_cards': [], 'budget_rows': []}
    if kind == 'executive':
        if not data:
            return result
        root = data[0]
        result.update(global_plan=root['global'], local_plan=root['local'], difference=root['difference'],
                      difference_percent=root.get('difference_percent'), branches=max(0, len(data) - 1),
                      plan=root.get('plan'), ddp=root.get('ddp'), global_markup=root.get('global_markup'),
                      local_markup=root.get('local_markup'), markup_difference=root.get('markup_difference'),
                      executive_types=[{**item, 'kind': {'Политика': 'Политики', 'Директор': 'Директора'}.get(item['name'], item['name'])} for item in root.get('children', [])])
        scale = max([abs(row[side] or ZERO) for row in data[1:] for side in ('global', 'local')] + [Decimal(1)])
        for row in sorted(data[1:], key=lambda row: abs(row['difference'] or ZERO), reverse=True):
            result['budget_rows'].append({'node': row, 'global_width': abs(row['global'] or ZERO) / scale * 100,
                                          'local_width': abs(row['local'] or ZERO) / scale * 100})
        return result
    if ledger is None:
        return result
    employees, registry, periods, types = {}, {}, {}, {}
    result['total'] = ledger['total']
    def empty(row):
        return {'subdivision': row['subdivision'], 'author': row['author'], 'unallocated': row['unallocated'],
                'amount': ZERO, 'bonus': ZERO, 'total': ZERO, 'rows': [], 'kinds': set(),
                'period_amounts': defaultdict(lambda: ZERO), 'period_links': defaultdict(dict)}
    def add(group, row):
        for name in ('amount', 'bonus', 'total'):
            group[name] += row[name]
        group['rows'].append(row)
        group['kinds'].add(row['kind'])
        group['period_amounts'][row['code']] += row['amount']
        if row.get('detail_url'):
            group['period_links'][row['code']].setdefault(row['kind'], row['detail_url'])
    for row in ledger['rows']:
        result['base'] += row['amount']
        result['bonus'] += row['bonus']
        if row['unallocated']:
            result['unallocated'] += row['total']
        identity = (row['subdivision'], row['author'])
        add(employees.setdefault(identity, empty(row)), row)
        add(registry.setdefault((*identity, row['kind']), dict(empty(row), kind=row['kind'])), row)
        totals = types.setdefault(row['kind'], {'kind': row['kind'], 'amount': ZERO, 'bonus': ZERO, 'total': ZERO, 'people': set()})
        for name in ('amount', 'bonus', 'total'):
            totals[name] += row[name]
        if not row['unallocated']:
            totals['people'].add(identity)
        period_key = row['code']
        card = periods.setdefault(period_key, {'code': period_key, 'label': 'Год' if period_key == '5' else display_period(row['period']), 'amount': ZERO, 'bonus': ZERO, 'total': ZERO, 'links': {}, 'kind_totals': {}})
        for name in ('amount', 'bonus', 'total'):
            card[name] += row[name]
        card['kind_totals'][row['kind']] = card['kind_totals'].get(row['kind'], ZERO) + row['total']
        if row.get('detail_url'):
            card['links'].setdefault(row['kind'], row['detail_url'])
    period_urls={}
    def url_for_period(url, selected):
        if not url:
            return ''
        codes=tuple(selected) if isinstance(selected,(list,tuple)) else (selected,)
        key=(url,codes)
        if key not in period_urls:
            parts = urlsplit(url)
            params = QueryDict(parts.query, mutable=True)
            params.setlist('period',list(codes))
            period_urls[key]=parts.path+'?'+params.urlencode()
        return period_urls[key]
    codes = sorted({row['code'] for row in ledger['rows'] if row['code']})
    result['period_totals'] = [sum((row['amount'] for row in ledger['rows'] if row['code'] == code), ZERO) for code in codes]
    result['period_columns'] = [{'code': code, 'label': 'Годовая премия' if code == '5' else f'Премия за {code} кв.'} for code in codes]
    selected_codes=period if isinstance(period,(list,tuple)) else [period]
    result['show_catchup']='5' in (codes if 'all' in selected_codes else selected_codes)
    result['quarters_only']=bool(codes) and all(code in ('1','2','3','4') for code in codes)
    result['premium_total_label']='Итого квартальных премий' if result['quarters_only'] else 'Итого премий за выбранные периоды'
    result['premium_possible_label']='Квартальные премии без учёта выполнения плана' if result['quarters_only'] else 'Премии выбранных периодов без учёта выполнения плана'
    for group in [*employees.values(), *registry.values()]:
        group['kinds'] = sorted(group['kinds'])
        group['detail_url'] = url_for_period(group['rows'][0].get('detail_url', ''), period)
        group['kind_links'] = [{'label': kind, 'url': url_for_period(next(row.get('detail_url', '') for row in group['rows'] if row['kind'] == kind), period)} for kind in group['kinds']]
        group['period_values'] = [group['period_amounts'][code] if code in group['period_amounts'] else None for code in codes]
        group['period_cells'] = [{'amount': group['period_amounts'][code] if code in group['period_amounts'] else None,
                                 'links': [{'label': kind, 'url': url} for kind, url in group['period_links'][code].items()]} for code in codes]
    result['employees'] = sorted(employees.values(), key=lambda row: (row['unallocated'], row['subdivision'], row['author']))
    result['registry_rows'] = sorted(registry.values(), key=lambda row: (row['unallocated'], row['subdivision'], row['author'], row['kind']))
    result['type_totals'] = [{**types[kind], 'people': len(types[kind]['people'])} if kind in types else
        {'kind': kind, 'amount': None, 'bonus': None, 'total': None, 'people': 0}
        for kind in dict.fromkeys([*ledger.get('kinds', []), *types])]
    def possible_total(rows):
        values = [row.get('possible') for row in rows]
        return sum(values, ZERO) if values and all(value is not None for value in values) else None
    for group in [*employees.values(), *registry.values()]:
        group['possible'] = possible_total(group['rows'])
    result['possible'] = possible_total(ledger['rows'])
    result['team_sections'] = []
    for index, item in enumerate(result['type_totals']):
        rows = [row for row in ledger['rows'] if row['kind'] == item['kind']]
        item['possible'] = possible_total(rows)
        result['team_sections'].append({**item,
            'rows': [row for row in result['registry_rows'] if row['kind'] == item['kind']],
            'period_totals': [sum((row['amount'] for row in rows if row['code'] == code), ZERO) for code in codes],
            'page_parameter': {'Политики': 'page_policies', 'Продажи': 'page_sales', 'Директора': 'page_directors'}.get(item['kind'], f'page_type_{index}')})
    result['people'] = sum(not row['unallocated'] for row in result['employees'])
    result['branches'] = len({row['subdivision'] for row in result['employees']})
    result['period_cards'] = [card for code, card in sorted(periods.items())]
    for card in result['period_cards']:
        card['possible'] = possible_total([row for row in ledger['rows'] if row['code'] == card['code']])
        card['type_totals'] = [{'kind': item['kind'], 'total': card['kind_totals'].get(item['kind'])}
                               for item in result['type_totals']]
    if 'plan_fact' in ledger:
        performance_items=ledger['plan_fact'] if kind in ('mine','detail') else ledger.get('coefficient_plan_fact',summary_performance(ledger['plan_fact']))
        result['performance_matrix'] = performance_matrix(performance_items, result['period_columns'])
        # Use the same rows for the cards and the plan/fact table in each tab.
        matrix = result['performance_matrix']
        for section in result['team_sections']:
            section['performance_matrix'] = {
                **matrix, 'rows': [row for row in matrix['rows'] if row['kind'] == section['kind']],
            }
    if 'department_plan_fact' in ledger:
        result['department_performance_matrix'] = performance_matrix(ledger['department_plan_fact'], result['period_columns'])
    result['remaining_targets'] = []
    for title, matrix in [('Всё подразделение', result.get('department_performance_matrix', {})),
                          ('По коэффициентам', result.get('performance_matrix', {}))]:
        for row in matrix.get('rows', []):
            targets = []
            for index, (column, cell) in enumerate(zip(matrix['columns'], row['cells'])):
                if cell is None:
                    continue
                # The detail view also builds its cards from the registry presentation.
                code = column['code']
                threshold = period_value(ledger, row['year'], code)
                cell = dict(cell, highlight_low=highlight_low_plan(code, cell.get('ratio'), threshold))
                if kind == 'team':
                    cell['under_threshold'] = below_threshold(code, cell.get('ratio'), threshold)
                    row['cells'][index] = cell
                plan, fact = cell.get('plan'), cell.get('fact')
                targets.append({**cell, 'label': column['label'], 'code': column['code'],
                    'remaining': max(plan - fact, ZERO) if plan is not None and plan > 0 and fact is not None else None})
            if kind == 'team' and row['total'] is not None:
                code = max((item['code'] for item in targets), default='5')
                threshold = period_value(ledger, row['year'], code)
                row['total'] = dict(row['total'], highlight_low=highlight_low_plan(code, row['total'].get('ratio'), threshold))
            display_targets = []
            for target in targets:
                ratio = target.get('ratio')
                display = {**target, 'progress': min(max(ratio * 100, ZERO), Decimal(100)) if ratio is not None else ZERO}
                display_targets.append(display)
            result['remaining_targets'].append({**row, 'title': title, 'targets': targets, 'display_targets': display_targets})
    if kind not in ('mine','detail'):
        from .team_target_layout import coefficient_cards
        result['remaining_targets'] = [row for row in result['remaining_targets'] if row['title'] != 'По коэффициентам'] + coefficient_cards(
            [row for row in result['remaining_targets'] if row['title'] == 'По коэффициентам'])
    from .team_target_layout import period_cards
    for row in result['remaining_targets']:
        row['display_targets']=period_cards(row['display_targets'],cumulative=ledger.get('original_rules',False))
    result['department_remaining_targets'] = [row for row in result['remaining_targets'] if row['title'] == 'Всё подразделение']
    for section in result['team_sections']:
        section['remaining_targets'] = [row for row in result['remaining_targets']
                                        if row['title'] == 'По коэффициентам' and row['kind'] == section['kind']]
    from .team_target_layout import layout
    from .department_slices import cards as slice_cards
    result['department_slice_targets']=slice_cards(ledger.get('department_slice_plan_fact',[]),cumulative=ledger.get('original_rules',False))
    for row in result['department_slice_targets']:
        for target in row['display_targets']:
            code = target['code']
            threshold = period_value(ledger, row['year'], code)
            target['highlight_low'] = highlight_low_plan(code, target['ratio'], threshold)
    result['team_target_rows']=layout(result)
    result['target_period_row']=bool(result['team_target_rows']) and all(len(line['cells'])==1 and len(line['cells'][0]['cards'])==1 for line in result['team_target_rows'])
    from .annual_accrual import enrich
    enrich(result, ledger)
    from .premium_forecast import enrich as enrich_forecast
    enrich_forecast(result,ledger)
    cards={card['code']:card for card in result['period_cards']}
    result['team_overview_rows']=[
        {'label':'Возможная премия','values':[cards.get(code,{}).get('possible') for code in codes],'total':result['possible']},
        {'label':'Премия по расчёту','values':[cards.get(code,{}).get('total') for code in codes],'total':result['total'],'primary':True},
    ]
    for item in result['type_totals']:
        result['team_overview_rows'].append({'label':item['kind'],'values':[cards.get(code,{}).get('kind_totals',{}).get(item['kind']) for code in codes],'total':item['total'],'detail':True})
    result['team_overview_rows'].append({'label':'В годовую премию · до условий выплаты','values':[cards.get(code,{}).get('annual_accrual') if code!='5' else None for code in codes],'total':result.get('annual_accrual')})
    from .zero_premium_reasons import enrich as enrich_zero_reasons
    enrich_zero_reasons(result,ledger)
    for section in result['team_sections']:
        section['premium_column_count']=len(codes)+3+(2 if result.get('forecast_100') else 0)
        if result['show_catchup'] and ledger.get('shareholder_forecast'):section['premium_column_count']+=2 if ledger.get('original_rules') else 1
        if not ledger.get('shareholder_forecast') and section['kind'] not in ('Директора','Кураторы'):section['premium_column_count']+=1
    if kind=='team' and ledger.get('shareholder_forecast'):
        from .shareholder_team_columns import enrich as enrich_team_columns
        enrich_team_columns(result,include_forecast=not ledger.get('hide_plan_targets'))
    if any('distributed_total' in row for row in ledger['rows']):
        from .distribution_reporting import enrich
        enrich(result,ledger)
    return result


def summary_performance(items):
    """Combine employee slices within one formula, never different bases/periods."""
    from .reports import number, ratio
    result=[];groups={}
    for item in items:
        author=str(item.get('scope_author') or '').strip()
        if not author or author=='Всё подразделение' or item.get('formula')=='Подразделение(Глобально)':
            result.append(item);continue
        key=tuple(str(item.get(field) or '').strip().casefold()
                  for field in ('subdivision','year','kind','formula','period'))
        if key not in groups:
            groups[key]=[]
            result.append(groups[key])
        groups[key].append(item)
    for index,item in enumerate(result):
        if not isinstance(item,list):continue
        merged={**item[0],'scope_author':'Всё подразделение'}
        for field in ('plan','fact'):
            values=[number(row[field]) if row.get(field) is not None else None for row in item]
            merged[field]=sum(values,ZERO) if all(v is not None for v in values) else None
        merged['ratio']=ratio(merged['fact'],merged['plan']) if merged['fact'] is not None else None
        result[index]=merged
    return result


def performance_matrix(items, period_columns):
    """Use the employee table's period axis without combining different bases."""
    from .reports_next import period_code
    from ..templatetags.report_format import report_cash, report_percent
    columns = [{'code': column['code'], 'label': 'Год' if column['code'] == '5' else column['code'] + ' кв.'}
               for column in period_columns]
    codes = {column['code'] for column in columns}
    groups = {}
    for item in items:
        code = '__total__' if str(item['period']).strip().casefold() == 'итого' else period_code(item['period'])
        if code not in codes and code != '__total__':
            continue
        global_base = (str(item.get('formula') or '').strip().casefold() == 'подразделение(глобально)'
                       or item.get('kind') == 'Всё подразделение')
        fields = ('subdivision', 'year', 'kind', 'formula', 'scope_author')
        key = tuple(str(item.get(field) or '').strip().casefold() for field in fields)
        # Preserve distinct source entries if a period occurs more than once.
        # Never sum cumulative targets or silently overwrite a source value.
        candidates = groups.setdefault(key, [])
        def matches(row):
            if code not in row['_periods']:
                return True
            old = row['_periods'][code]
            return (global_base
                    and report_cash(old.get('plan')) == report_cash(item.get('plan'))
                    and report_cash(old.get('fact')) == report_cash(item.get('fact'))
                    and report_percent(old.get('ratio')) == report_percent(item.get('ratio')))
        row = next((row for row in candidates if matches(row)), None)
        if row is None:
            row = {field: item.get(field) for field in ('subdivision', 'year', 'kind', 'formula', 'scope_author')}
            row['_periods'] = {}
            candidates.append(row)
        row['_periods'][code] = item
    rows = []
    for candidates in groups.values():
        for row in candidates:
            row['cells'] = [row['_periods'].get(column['code']) for column in columns]
            row['total'] = row['_periods'].get('__total__')
            del row['_periods']
            rows.append(row)
    return {'columns': columns, 'rows': rows, 'colspan': 4 + 3 * len(columns)}


def personal_details(ledger, query, *, period_codes=None):
    """Expose existing goal bases and the product matrix, without recalculating pay."""
    from calendar import monthrange
    from datetime import date
    from django.urls import reverse
    from .reports_next import period_code, selected_periods
    from .curators import personal_sections
    goals, sections = [], []
    personal=personal_sections(ledger.get('sections', []))
    multiple_curator_branches=len({s.get('branch') for s in personal if s['kind']=='Кураторы' and s.get('branch')})>1
    for section in personal:
        data, kind = section['data'], section['kind']
        if ledger.get('shareholder_forecast') and not ledger.get('hide_plan_targets') and not data.get('extended_forecast'):
            from .extended_premium_forecast import enrich as enrich_matrix_forecast
            enrich_matrix_forecast(data,ledger)
        for index, label in enumerate(data['periods']):
            block = data['detail_totals'][index]
            plan, fact, ratio = block[14:17]
            code = period_code(label)
            personal_target=data.get('personal_plan_targets',{}).get(code)
            if personal_target:plan,fact,ratio=(personal_target[key] for key in ('plan','fact','ratio'))
            remaining = max(plan - fact, ZERO) if plan is not None and plan > 0 and fact is not None else None
            threshold=period_value(ledger,query.get('year',ledger.get('payout_threshold_year')),code)
            first_quarter = code == '1'
            goals.append({'period': display_period(label), 'kind': kind, 'branch':section.get('branch',''), 'plan': plan, 'fact': fact, 'ratio': ratio,
                'remaining': remaining, 'first_quarter': first_quarter,
                'threshold_remaining': max(plan * threshold - fact, ZERO) if not first_quarter and plan is not None and plan > 0 and fact is not None and threshold is not None else None,
                'personal_plan':bool(personal_target),'global_scope':False if personal_target else data.get('global_subdivision_mode', False), 'threshold': threshold,
                'under_threshold': below_threshold(code, ratio, threshold),
                'highlight_low': highlight_low_plan(code, ratio, threshold),
                'progress': min(max(ratio * 100, ZERO), Decimal(100)) if ratio is not None else ZERO,
                'possible': block[13], 'calculated': block[17], 'bonus': block[18], 'reward_at_target': None,
                'reward_reason': 'Выполнение считается по всему подразделению, а личная премия зависит от будущих личных отгрузок, товаров и ступеней скидки. Эти данные пока неизвестны.' if data.get('global_subdivision_mode') else 'В сохранённом расчёте нет отдельного прогноза премии при 100%. Для него нужно знать структуру будущих личных продаж и ставок.',
                'gap': max(block[13] - block[17], ZERO) if block[13] is not None else None})
            if personal_target:
                goals[-1]['reward_reason']='Показан распределённый личный план. Для прогноза премии при 100% нужны будущие отгрузки, ставки и выполнение остальных условий выплаты.'
        def matrix_metrics(blocks):
            result = []
            for index, label in enumerate(data['periods']):
                block = blocks[index]
                plan, fact, ratio = block[14:17]
                code = period_code(label)
                threshold = plan_highlight_threshold(code, period_value(ledger,query.get('year',ledger.get('payout_threshold_year')),code))
                result.append({'plan': plan, 'fact': fact, 'possible': block[13], 'remaining': max(plan - fact, ZERO) if plan is not None and plan > 0 and fact is not None and code != '1' else None,
                    'ratio': ratio, 'calculated': block[17],
                    'forecast_quarter':block[20] if data.get('extended_forecast') else None,
                    'forecast_annual':block[21] if data.get('extended_forecast') else None,
                    'status': 'nr-matrix-good' if ratio is not None and ratio >= (threshold if threshold is not None else PLAN_REFERENCE) else 'nr-matrix-low' if ratio is not None else ''})
            basis_index = max(range(len(data['periods'])), key=lambda index: period_code(data['periods'][index]))
            basis = result[basis_index]
            return {'metrics': result, 'total_metrics': {**basis, 'possible': blocks[-1][13], 'calculated': blocks[-1][17],
                'forecast_quarter':blocks[-1][20] if data.get('extended_forecast') else None,
                'forecast_annual':blocks[-1][21] if data.get('extended_forecast') else None}, 'bonus': blocks[-1][18], 'total': blocks[-1][19]}
        def matrix(node, branch, author, planning='', group=''):
            level = node['level']
            if level == 2:
                planning = node['label']
            if level == 3:
                group = node['label']
            target = query.copy()
            target['type'], target['run'] = kind, '1'
            target.setlist('subdivision', [branch])
            target.setlist('author', [author])
            for key, value in [('planning', planning), ('goods', group), ('brand', node['label'] if level == 4 else '')]:
                if value and value not in ('*', '—'):
                    target.setlist(key, [value])
                else:
                    target.pop(key, None)
            detail_url = reverse('motivation_report_next', args=['detail']) + '?' + target.urlencode() + '#next-deep-calculation'
            year = int(query['year'])
            codes = period_codes if period_codes is not None else selected_periods(query)
            code = codes[0] if len(codes) == 1 else 'all'
            first_month, last_month = (int(code) * 3 - 2, int(code) * 3) if code in ('1', '2', '3', '4') else (1, 12)
            deals = QueryDict(mutable=True)
            for key, value in {'type': kind, 'subdivision': branch, 'author': author, 'run': '1',
                               'start': date(year, first_month, 1).isoformat(),
                               'end': date(year, last_month, monthrange(year, last_month)[1]).isoformat()}.items():
                deals[key] = value
            for key, value in [('planning', planning), ('goods', group), ('brand', node['label'] if level == 4 else '')]:
                if value and value not in ('*', '—'):
                    deals[key] = value
            deal_links = []
            for selected in (['5'] if '5' in codes else codes):
                start, end = (int(selected) * 3 - 2, int(selected) * 3) if selected != '5' else (1, 12)
                link = deals.copy()
                link['start'] = date(year, start, 1).isoformat()
                link['end'] = date(year, end, monthrange(year, end)[1]).isoformat()
                deal_links.append({'label': 'Год' if selected == '5' else selected + ' кв.', 'url': reverse('motivation_report_next', args=['deals']) + '?' + link.urlencode()})
            return {'source_label':node['label'],'label': 'Остальное' if ledger.get('hide_plan_targets') and level == 1 and node['label'] == 'Подразделение' else node['label'], 'level': level,
                'values': [block[19] for block in node['values']], **matrix_metrics(node['values']),
                'detail_url': detail_url,
                'deals_url': deal_links[0]['url'], 'deal_links': deal_links,
                'children': [matrix(child, branch, author, planning, group) for child in node['children']]}
        groups = []
        for branch in data['nodes']:
            for author in branch['children']:
                if author.get('unallocated'):
                    continue
                groups.append({'branch': branch['label'], 'author': author['label'], **matrix_metrics(author['values']),
                    'children': [matrix(node, branch['label'], author['label']) for node in author['children']],
                    'formula_groups': [matrix(node, branch['label'], author['label']) for node in author.get('formula_groups', [])]})
        from .personal_execution import rows as execution_rows
        for group in groups:group['execution_rows']=execution_rows(ledger,data,kind,group['branch'])
        sections.append({'kind': kind, 'periods': [display_period(label) for label in data['periods']], 'groups': groups, 'global_scope': data.get('global_subdivision_mode', False),
                         'forecast_columns':2 if data.get('extended_forecast') else 0,
                         'metric_columns': len(data['periods']) * (6 if data.get('extended_forecast') else 4) + (8 if data.get('extended_forecast') else 6) - (0 if '5' in (period_codes if period_codes is not None else selected_periods(query)) else 1), 'division': matrix_metrics(data['division_execution']) if data.get('division_execution') else None})
    # Premium components are additive; cumulative sales targets are not.
    latest = {}
    for goal in goals:
        if goal['kind'] not in latest or period_code(goal['period']) > period_code(latest[goal['kind']]['period']):
            latest[goal['kind']] = goal
    basis = next(iter(latest.values())) if len(latest) == 1 and not multiple_curator_branches else None
    goal_total = {'plan': None, 'fact': None, 'ratio': None, 'threshold_remaining': None, 'first_quarter': False, 'global_scope': False, **(basis or {}), 'is_total': True, 'period': 'Итого за выбранные периоды', 'kind': '',
        'possible': sum((goal['possible'] or ZERO for goal in goals), ZERO),
        'calculated': sum((goal['calculated'] or ZERO for goal in goals), ZERO),
        'reward_at_target': None, 'remaining': basis['remaining'] if basis and not basis['first_quarter'] else None,
        'reward_reason': 'Прогноз итоговой премии при 100% пока не рассчитан: неизвестны будущие личные отгрузки, товары и ступени скидки.',
        'basis_note': ('Цель — ' + basis['period'] + '. Квартальная и годовая цели пересекаются, поэтому план, факт и остаток учтены один раз. Возможная премия и премия по расчёту суммируются за выбранные периоды.') if basis else ('Выполнение куратора проверяется отдельно в каждом подразделении. Общий процент не рассчитывается; складываются только премии.' if multiple_curator_branches else 'Выбрано несколько видов мотивации с разными базами выполнения. Единого плана, факта, процента и остатка до 100% нет; смотрите цели по видам. Суммы премий сложены за выбранные периоды.')}
    if ledger.get('hide_plan_targets'):
        goal_total['basis_note']='Премии по расчёту суммируются за выбранные периоды. Выполнение проверяется по базе каждого вида мотивации и подразделения.'
    return {'goals': goals, 'goals_with_total': [*goals, goal_total] if goals else [], 'goal_total': goal_total, 'product_sections': sections}



def new_detail_labels(data):
    """Labels for the new tab only; legacy reports keep their terminology."""
    data = dict(data)
    data['periods'] = [display_period(label) for label in data['periods']]
    data['headers'] = [dict(header) for header in data['headers']]
    for index, label, explanation in [
        (13, 'Возможная премия', 'Премия по уже совершённым отгрузкам до применения условий выплаты; это не прогноз премии при 100% плана.'),
        (17, 'Премия по расчёту', 'Премия с учётом условий выполнения плана. Не подтверждает фактическую выплату.'),
        (18, 'Годовая доплата за кварталы', 'Годовая корректировка квартальных премий. Не сама годовая премия.'),
        (19, 'Всего по расчёту', 'Премия по расчёту плюс годовая доплата за кварталы.')]:
        data['headers'][index].update(label=label, title=explanation)
    return data





def subdivision_summaries(ledger,columns):
    """Selected ledger only; keep original branches and annual contributions."""
    from .annual_accrual import total as annual_total
    groups=defaultdict(list)
    for row in ledger['rows']:groups[row['subdivision']].append(row)
    def values(rows):
        return {'people':len({row['author'] for row in rows if not row['unallocated']}),
            'amount':sum((row['amount'] for row in rows),ZERO),
            'bonus':sum((row['bonus'] for row in rows),ZERO),
            'total':sum((row['total'] for row in rows),ZERO),
            'annual_accrual':annual_total(rows),
            'periods':[{'amount':sum((row['amount'] for row in rows if row['code']==column['code']),ZERO),
                'annual_accrual':annual_total([row for row in rows if row['code']==column['code']])}
                for column in columns]}
    return [{'branch':branch,**values(rows),
        'types':[{'kind':kind,**values([row for row in rows if row['kind']==kind])}
                 for kind in ledger['kinds'] if any(row['kind']==kind for row in rows)]}
        for branch,rows in sorted(groups.items())]
