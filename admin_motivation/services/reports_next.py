"""Role-based preview reports. Legacy reports remain independent."""
from collections import defaultdict
from contextlib import contextmanager
from decimal import Decimal
from django.core.exceptions import PermissionDenied, ValidationError
from base.access import role_for, ADMIN, DIRECTOR, FINANCIER, BRANCH_DIRECTOR, DEPUTY_DIRECTOR, POLITICIAN, PERSONAL_ROLES, CURATOR, REPORT_ROLES
from base.report_access import politician_scope, scoped_values
from ..models import GlobalCoeffVersion, SalesPlanScenario, Goods, Subdivision, DirectorEmployee
from .reports import load_report, number

CATALOG = {
    'overview': ('Обзор премий', 'Фактические премии по подразделениям и видам мотивации, план и выполнение.'),
    'mine': ('Моя премия', 'Своя премия, доплаты и объяснение расчёта.'),
    'team': ('Премии команды', 'Премии сотрудников доступных подразделений.'),
    'registry': ('Реестр премий к выплате', 'Рассчитанные суммы по сотрудникам и периодам для проверки финансистом.'),
    'executive': ('Сводный отчёт: план премий', 'Глобальные коэффициенты и коэффициенты подразделений на одинаковом плане.'),
    'deals': ('Факт закрытых сделок', 'Фактические отгрузки, авторы сделок и возможная мотивация.'),
    'detail': ('Детальный расчёт', 'Отгрузки, ставки K0–K4, условия выполнения и итоговая премия.'),
}
def period_options():
    from .main_quarter_mode import periods
    return [('all','Все доступные периоды')]+[(q,'Год' if q=='5' else q+' квартал') for q in periods()]

PERIODS=period_options()


def available(user):
    role = role_for(user, 'motivation')
    keys = ['detail', 'deals']
    if role in (*PERSONAL_ROLES, ADMIN, BRANCH_DIRECTOR, DEPUTY_DIRECTOR):
        keys.insert(0, 'mine')
    if role not in PERSONAL_ROLES:
        keys.insert(0, 'team')
    if role in (ADMIN, FINANCIER, BRANCH_DIRECTOR, DEPUTY_DIRECTOR, POLITICIAN,CURATOR):
        keys.append('registry')
    if role in (ADMIN,DIRECTOR,FINANCIER):keys.append('overview')
    if role not in REPORT_ROLES:
        keys.append('executive')
    catalog = {key: CATALOG[key] for key in keys}
    if role in (BRANCH_DIRECTOR, DEPUTY_DIRECTOR):
        catalog['mine'] = ('Премия сотрудника' if role == BRANCH_DIRECTOR else 'Моя премия/Премия сотрудников', 'Премия выбранного сотрудника в рамках доступных подразделений и видов мотивации.')
    return catalog


def visible_catalog(user):
    return {key:value for key,value in available(user).items() if key!='mine'}


def period_code(label):
    name = str(label or '').strip().casefold()
    if ' · ' in name:
        name = name.split(' · ', 1)[1]
    return '5' if name == 'год' else name[0] if name and name[:1] in '1234' else ''


def selected_periods(query):
    values = list(dict.fromkeys(query.getlist('period'))) or ['all']
    if len(values) > 5 or any(value not in dict(period_options()) for value in values) or 'all' in values and len(values) > 1:
        raise ValidationError('Выберите корректные периоды премии.')
    from .main_quarter_mode import periods
    return list(periods()) if values == ['all'] else sorted(values)


def period_label(query):
    values = list(dict.fromkeys(query.getlist('period')))
    if not values or values == ['all'] or set(values) == {code for code,label in period_options() if code!='all'}:
        return 'Все доступные периоды'
    labels = dict(period_options())
    return ', '.join(labels[value] for value in sorted(values) if value in labels)


def selected_types(query, allowed=None):
    allowed = list(['Политики', 'Продажи', 'Директора', 'Кураторы'] if allowed is None else allowed)
    if not allowed:
        raise PermissionDenied
    values = list(dict.fromkeys(value for value in query.getlist('type') if value))
    if len(values) > len(allowed) or any(value not in allowed for value in values):
        raise PermissionDenied
    return values or allowed


def preview_scope(user):
    """Personal preview includes directors, without their team-wide author scope."""
    if role_for(user, 'motivation') not in (*PERSONAL_ROLES, BRANCH_DIRECTOR):
        return None
    if role_for(user,'motivation')==CURATOR:return politician_scope(user)
    if role_for(user,'motivation')=='Продажи':
        from ..models import SalesEmployee
        if SalesEmployee.objects.filter(user=user).exists():return politician_scope(user)
    access = getattr(user, 'motivation_report_access', None)
    if not access or not access.deal_author.strip():
        return None
    scope = politician_scope(user)
    if not scope:
        return None
    scope = {**scope, 'author': access.deal_author.strip(), 'all_authors': False}
    scope.pop('director_author', None)
    return scope


def restrict(user, query, *, access_scope=None):
    if len(query.get('search', '')) > 255:
        raise ValidationError('Поисковый запрос слишком длинный.')
    for field in ('planning', 'goods', 'brand', 'author', 'subdivision'):
        items = query.getlist(field)
        if len(items) > 100 or any(len(value) > 255 for value in items):
            raise ValidationError('Слишком много значений фильтра или слишком длинное значение.')
    scope = access_scope if access_scope is not None else politician_scope(user)
    if role_for(user, 'motivation') in REPORT_ROLES and not scope:
        raise PermissionDenied
    if scope and role_for(user, 'motivation') in (BRANCH_DIRECTOR, DEPUTY_DIRECTOR):
        branches = scope['subdivision'] if isinstance(scope['subdivision'], list) else [scope['subdivision']]
        if any(value not in branches for value in query.getlist('subdivision')):
            raise PermissionDenied
    allowed = scope.get('type', []) if scope else ['Политики', 'Продажи', 'Директора', 'Кураторы']
    allowed = [allowed] if isinstance(allowed, str) else allowed
    selected = selected_types(query, allowed)
    explicit = list(dict.fromkeys(query.getlist('period')))
    codes = selected_periods(query)
    period = 'all' if not explicit or explicit == ['all'] else codes[0] if len(codes) == 1 else codes
    return scope, selected, period


@contextmanager
def current_run(execution, connector=None):
    """The result table is replaceable: never label it as an arbitrary past run."""
    from ..conns import connect_database
    connection, cursor, locked = None, None, False
    from .closing_coefficient import correction_mode
    correction_token=correction_mode.set(execution.parameters.get('manager_correction_mode','legacy'))
    try:
        connection, cursor = (connector or connect_database)('vm-dwh', 'DataWH')
        connection.timeout = 30
        cursor.execute("DECLARE @r int; EXEC @r=sys.sp_getapplock @Resource=N'PortalMotivationCalculation',@LockMode=N'Shared',@LockOwner=N'Session',@LockTimeout=0; SELECT @r;")
        result = cursor.fetchone()
        if not result or result[0] < 0:
            raise ValidationError('Выполняется расчёт. Дождитесь завершения и повторите запрос.')
        locked = True
        variant = execution.parameters.get('variant', 'main')
        if variant not in ('main', 'all_2026', 'separate_2026'):
            raise ValidationError('Неизвестный вариант расчёта.')
        cursor.execute("SELECT TOP (1) RunId,State_ FROM motivation.PortalMotivationRun WHERE COALESCE(JSON_VALUE(Parameters_,'$.variant'),N'main')=? ORDER BY StartedAt DESC", variant)
        latest = cursor.fetchone()
        if not latest or str(latest[0]).casefold() != str(execution.run_id).casefold() or latest[1] != 'completed':
            raise ValidationError('Таблица результатов относится к другому или незавершённому запуску. Выберите последний завершённый расчёт; архивные суммы пока не сохраняются.')
        yield
    finally:
        correction_mode.reset(correction_token)
        if connection is not None:
            try:
                if locked:
                    cursor.execute("EXEC sys.sp_releaseapplock @Resource=N'PortalMotivationCalculation',@LockOwner=N'Session';")
            finally:
                connection.close()


def actual_reports(user, execution, query, *, detailed=False, access_scope=None, period_authors_only=False, compact_summary=False):
    scope, kinds, period = restrict(user, query, access_scope=access_scope)
    expected_year = str(execution.parameters.get('fact_year', ''))
    year = query.get('year', expected_year)
    if year != expected_year:
        raise ValidationError('Год должен совпадать с годом выбранного расчёта.')
    currency = query.get('currency', 'USD')
    if currency not in ('USD', 'RUB'):
        raise ValidationError('Выберите USD или RUB.')
    results, ledger, plan_fact, department = [], [], [], []
    from .annual_accrual import SNAPSHOT_VERSION
    snapshot_options = ({'annual_accrual_snapshot': True}
                        if execution.parameters.get('annual_accrual_source') == SNAPSHOT_VERSION else {})
    for kind in kinds:
        values = {'TypeCoeff_': kind, 'Subdivision': query.getlist('subdivision'), 'DealAuthor': query.getlist('author'),
                  'gp_sales': query.getlist('planning'), 'GPGoods': query.getlist('goods'), 'Brend': query.getlist('brand'), 'Years': [year], 'Currency': currency}
        if scope:
            values = scoped_values('manager-detail', values, scope)
        data = load_report('manager-detail', values, access_scope=scope, premium_period=period, summary_only=not detailed, include_performance=True, **snapshot_options, **({'period_authors_only':True} if period_authors_only else {}), **({'compact_summary':True} if compact_summary and not detailed else {}))
        from .motivation_performance import presentation_rows, DEPARTMENT
        plan_fact.extend(presentation_rows(data.get('motivation_performance', []), kind))
        department.extend(presentation_rows(data.get('department_performance', []), DEPARTMENT))
        if detailed:
            results.append({'kind': kind, 'data': data})
        summary = data['period_summary']
        from .annual_accrual import lookup
        annual = lookup(data.get('annual_accrual', []))
        for item in summary['rows']:
            for index, column in enumerate(summary['columns']):
                amount = item['values'][index]
                if amount is None:
                    continue
                entry = {'subdivision': item['subdivision'], 'author': item['author'], 'unallocated': item.get('unallocated', False),
                    'kind': kind, 'period': column['label'], 'code': period_code(column['label']), 'amount': amount,
                    'bonus': Decimal(0), 'currency': currency,
                    'possible': item.get('possible_values', [None] * len(summary['columns']))[index]}
                ledger.append(entry)
            # Current Q4/year pilot has no catch-up payments, including exports.
        from .distribution_reporting import apply
        apply(ledger,execution,kind,values,selected_periods(query),product_filtered=any(query.getlist(f) for f in ('planning','goods','brand')))
        # Distribution may add sales recipients absent from calculation rows.
        # Enrich after the join so their missing contribution does not erase
        # the known annual total of the rest of the team.
        if not detailed:
            for entry in ledger:
                if entry['kind'] == kind:
                    entry['annual_accrual'] = annual.get((entry['subdivision'], entry['author'], entry['code']),
                        Decimal(0) if snapshot_options and entry['code'] in ('1','2','3','4') else None)


    for item in ledger:
        item['total'] = item['amount'] + item['bonus']
    frozen_thresholds=[{'date':v['from'],'threshold':v['payout_threshold']} for v in execution.export_snapshot.get('versions',[]) if v.get('payout_threshold') is not None]
    threshold=number(execution.parameters['payout_threshold']) if execution.parameters.get('payout_threshold') is not None else None
    if frozen_thresholds:
        from .version_thresholds import for_date
        threshold=for_date(frozen_thresholds,str(year)+'-12-31',threshold if threshold is not None else Decimal('.8'))
    return {'payout_threshold_timeline':frozen_thresholds,'payout_threshold_year':year,'payout_threshold': threshold, 'kinds': kinds, 'has_unallocated': any(row['unallocated'] for row in ledger), 'sections': results, 'rows': ledger, 'total': sum((item['total'] for item in ledger), Decimal(0)), 'currency': currency, 'plan_fact': plan_fact, 'department_plan_fact': department}


def frozen_versions(execution):
    snapshot = execution.export_snapshot
    entries = snapshot.get('versions', [])
    if not entries:
        raise ValidationError('В запуске не сохранены версии коэффициентов. Сравнение по текущим ставкам вместо исторических запрещено.')
    versions = list(GlobalCoeffVersion.objects.filter(pk__in=[entry['id'] for entry in entries]).order_by('effective_from', 'pk'))
    expected = {entry['id']: entry for entry in entries}
    if len(versions) != len(entries) or any(version.revision != expected[version.pk]['revision'] for version in versions):
        raise ValidationError('Коэффициенты этого запуска изменены или удалены. Для достоверного сравнения нужен неизменённый набор.')
    for version in versions:
        if version.effective_from.isoformat() != expected[version.pk]['from']:
            raise ValidationError('Изменились даты версий расчёта.')
    # Reference edits also affect join keys; do not silently reinterpret history.
    current_goods = {row.pk: row for row in Goods.objects.filter(pk__in=[row['id'] for row in snapshot.get('goods', [])])}
    for item in snapshot.get('goods', []):
        row = current_goods.get(item['id'])
        if row is None or any(getattr(row, field) != item[field] for field in ('goods_key', 'planning_group_sales', 'group', 'brand')):
            raise ValidationError('Классификация товаров изменилась после расчёта.')
    from ..models import TypeCoeff, SegmentCoeff, VariationCalculate, KindManagerCoeff
    for name, model in [('types', TypeCoeff), ('segments', SegmentCoeff), ('formulas', VariationCalculate), ('periods', KindManagerCoeff)]:
        current = {row['id']: row for row in model.objects.values()}
        for item in snapshot.get(name, []):
            if current.get(item['id']) != item:
                raise ValidationError('Справочники коэффициентов изменились после расчёта.')
    branches = dict(Subdivision.all_objects.values_list('pk', 'subdivision_key'))
    if any(branches.get(item['id']) != item['subdivision_key'] for item in snapshot.get('branches', [])):
        raise ValidationError('Подразделения изменились после расчёта.')
    from .subdivision_aliases import rules
    if sorted([list(row) for row in snapshot.get('aliases', [])]) != sorted([list(row) for row in rules()]):
        raise ValidationError('Объединения подразделений изменились после расчёта.')
    return versions


def default_plan(execution):
    return SalesPlanScenario.objects.filter(is_deleted=False, source_version=execution.parameters.get('plan_version', ''),
        loaded_at__isnull=False, loaded_at__lte=execution.started_at).order_by('-loaded_at', '-pk').first()


def planned_budget(execution, scenario, query):
    """Same plan amounts, employees and dated coefficients on both sides."""
    from .comparison import Index, coefficient_rows
    from .director_comparison import DirectorIndex
    from .plan_summary import empty_bucket, node, add, empty_global_parts
    from .subdivision_aliases import mapping, canonical
    from .subdivision_scope import included
    versions = frozen_versions(execution)
    year = int(query.get('year', execution.parameters['fact_year']))
    periods = selected_periods(query)
    kinds = {'Политики': 'policies', 'Продажи': 'sales', 'Директора': 'directors','Кураторы':'curators'}
    included_kinds = [kinds[value] for value in selected_types(query, kinds)]
    ids = [version.pk for version in versions]
    indexes = {side: Index(coefficient_rows(ids, subdivision=local)) for side, local in [('global', False), ('local', True)]}
    directors = {side: DirectorIndex(ids, local=local) for side, local in [('global', False), ('local', True)]}
    from ..models import CuratorCoefficient,CuratorEmployee
    curator_index=DirectorIndex(ids,local=True,coefficient_model=CuratorCoefficient,merge_aliases=False)
    curator_bindings={(employee,branch.casefold()) for employee,branch in CuratorEmployee.subdivisions.through.objects.filter(curatoremployee__is_archived=False).values_list('curatoremployee_id','subdivision__subdivision_key')}
    lines = scenario.lines.exclude(subdivision='').filter(plan_date__year=year).order_by()
    aliases, buckets = mapping(), {}
    director_scope = query.get('director_scope', 'active')
    if director_scope not in ('active', 'coefficients'):
        raise ValidationError('Выберите состав директоров.')
    active_staff = {}
    if director_scope == 'active':
        bindings = DirectorEmployee.subdivisions.through.objects.filter(directoremployee__is_archived=False).values_list('directoremployee_id', 'subdivision__subdivision_key')
        for employee, branch in bindings.iterator(chunk_size=2000):
            active_staff.setdefault(canonical(branch, aliases), set()).add(employee)
    quarter_share = number(execution.parameters.get('quarter_share'))
    annual_share = number(execution.parameters.get('year_share'))
    if not quarter_share.is_finite() or not annual_share.is_finite() or not 0 <= quarter_share <= 100 or not 0 <= annual_share <= 100 or quarter_share + annual_share != 100:
        raise ValidationError('В запуске нет корректного распределения квартальной и годовой премии.')
    quarter_share, annual_share = quarter_share / 100, annual_share / 100
    selected_subdivisions = query.getlist('subdivision')
    for field, model_field in [('planning', 'planning_group_sales'), ('goods', 'group'), ('brand', 'brand')]:
        if query.getlist(field):
            lines = lines.filter(**{model_field + '__in': query.getlist(field)})
    for day, original, pg, group, brand, amount, ddp, segments, sources in lines.values_list('plan_date', 'subdivision', 'planning_group_sales', 'group', 'brand', 'amount_usd', 'amount_ddp_usd', 'segment_amounts','source_subdivisions').iterator(chunk_size=2000):
        q_share=quarter_share if str((day.month-1)//3+1) in periods else Decimal(0)
        y_share=annual_share if day.month>=10 and '5' in periods else Decimal(0)
        share=q_share+y_share
        sub = original if included_kinds==['curators'] else canonical(original, aliases)
        if execution.parameters.get('transition_rule') and execution.parameters.get('calculation_subdivisions')!='all' and original not in ('Д-Москва', 'ТЕРМОТРЕЙД') and included_kinds!=['curators']:
            continue
        if not included(original, aliases) or selected_subdivisions and (sub.casefold() not in {v.casefold() for v in selected_subdivisions} if included_kinds==['curators'] else sub not in selected_subdivisions):
            continue
        version = next((version for version in reversed(versions) if version.effective_from <= day), None)
        if version is None:
            raise ValidationError('В плане есть даты вне сохранённой цепочки коэффициентов расчёта.')
        if any(f'O{i}' not in segments for i in range(5)):
            raise ValidationError('План не содержит распределение по ступеням O0–O4.')
        amounts = [number(segments[f'O{i}']) for i in range(5)]
        bucket = buckets.setdefault(sub, empty_bucket())
        parts=bucket.setdefault('global_parts',empty_global_parts())
        bucket['plan'] += amount
        bucket['ddp'] = add(bucket['ddp'], ddp)
        for kind, target in kinds.items():
            from .motivation_exclusions import amounts_for
            kind_amounts=amounts_for(kind,segments,pg,sources)
            if not any(kind_amounts):continue
            if target not in included_kinds or target in ('directors','curators'):
                continue
            for side in ('global', 'local'):
                matrix, _ = indexes[side].coefficients(version.pk, sub if side == 'local' else '', pg, group, brand, kinds=[kind])
                base_value = sum((rate * usd for rate, usd in zip(matrix[0], kind_amounts)), Decimal(0))
                value=base_value*share
                bucket[side][target] += value
                if side=='global':
                    parts['quarter'][target]+=base_value*q_share
                    parts['annual'][target]+=base_value*y_share
        if 'curators' in included_kinds and any((employee,original.casefold()) in curator_bindings for employee in curator_index.employees.get((version.pk,original.casefold()),())):
            curator_amounts=amounts_for('Директора',segments,pg,sources)
            staff=curator_index.by_employee(version.pk,original,pg,group,brand,curator_amounts)
            value=sum((amount for employee,amount in staff.items() if (employee,original.casefold()) in curator_bindings),Decimal(0))
            staff={employee:amount for employee,amount in staff.items() if (employee,original.casefold()) in curator_bindings}
            if staff:
                matrix,_=indexes['global'].coefficients(version.pk,'',pg,group,brand,kinds=['Кураторы'])
                global_value=sum((rate*usd for rate,usd in zip(matrix[0],curator_amounts)),Decimal(0))*len(staff)
                bucket['global']['curators']+=global_value*share
                bucket['local']['curators']+=value*share
                parts['quarter']['curators']+=global_value*q_share
                parts['annual']['curators']+=global_value*y_share
        if 'directors' in included_kinds:
            from .motivation_exclusions import amounts_for
            director_amounts=amounts_for('Директора',segments,pg,sources)
            staff = directors['local'].by_employee(version.pk, sub, pg, group, brand, director_amounts)
            if director_scope == 'active':
                staff = {employee: value for employee, value in staff.items() if employee in active_staff.get(sub, set())}
            global_base = directors['global'].motivation(version.pk, '', pg, group, brand, director_amounts)
            global_amount=global_base*share
            parts['quarter']['directors']+=global_base*q_share*len(staff)
            parts['annual']['directors']+=global_base*y_share*len(staff)
            bucket['global']['directors'] += global_amount * len(staff)
            bucket['local']['directors'] += sum(staff.values(), Decimal(0)) * share
            for employee, value in staff.items():
                entry = bucket['staff'].setdefault(employee, {'plan': Decimal(0), 'ddp': Decimal(0), 'global': Decimal(0), 'local': Decimal(0), 'global_quarter':Decimal(0),'global_annual':Decimal(0)})
                entry['plan'] += amount
                entry['ddp'] = add(entry['ddp'], ddp)
                entry['global'] += global_amount
                entry['global_quarter']+=global_base*q_share
                entry['global_annual']+=global_base*y_share
                entry['local'] += value * share
    company = empty_bucket()
    company['global_parts']=empty_global_parts()
    for bucket in buckets.values():
        company['plan'] += bucket['plan']
        company['ddp'] = add(company['ddp'], bucket['ddp'])
        for employee, values in bucket['staff'].items():
            staff = company['staff'].setdefault(employee, {'plan': Decimal(0), 'ddp': Decimal(0), 'global': Decimal(0), 'local': Decimal(0), 'global_quarter':Decimal(0),'global_annual':Decimal(0)})
            for key in staff:
                staff[key] = add(staff[key], values[key])
        for side in ('global', 'local'):
            for kind in included_kinds:
                company[side][kind] += bucket[side][kind]
                if side=='global':
                    for part in ('quarter','annual'):
                        company['global_parts'][part][kind]+=bucket['global_parts'][part][kind]
    names = {item['employee_id']: item['employee__full_name'] for item in execution.export_snapshot.get('employees', [])}
    result = [node('Компания', company, names, included_kinds)] if buckets else []
    result += [node(sub, bucket, names, included_kinds) for sub, bucket in sorted(buckets.items())]
    def differences(nodes):
        for item in nodes:
            item['difference_percent'] = item['difference'] / abs(item['global']) if item['global'] else Decimal(0) if not item['difference'] else None
            differences(item.get('children', []))
    differences(result)
    return result


def employee_context(user, query):
    """Normalize one trusted branch and worker type for the employee report."""
    scope, kinds, _ = restrict(user, query)
    if not scope:
        raise PermissionDenied
    branches = scope['subdivision'] if isinstance(scope['subdivision'], list) else [scope['subdivision']]
    allowed = scope['type'] if isinstance(scope['type'], list) else [scope['type']]
    branch = query.getlist('subdivision')[0] if query.getlist('subdivision') else branches[0]
    worker = query.getlist('type')[0] if query.getlist('type') else 'Политики' if 'Политики' in allowed else allowed[0]
    query.setlist('subdivision', [branch])
    query.setlist('type', [worker])
    return {'branches': branches, 'types': allowed, 'branch': branch, 'worker': worker}


def employee_authors(user, branch, worker, year):
    from base.report_access import worker_scope
    scope = politician_scope(user)
    if not scope:
        raise PermissionDenied
    branches = scope['subdivision'] if isinstance(scope['subdivision'], list) else [scope['subdivision']]
    allowed = scope['type'] if isinstance(scope['type'], list) else [scope['type']]
    if branch not in branches or worker not in allowed:
        raise PermissionDenied
    scope = worker_scope(scope, 'manager-detail', {'TypeCoeff_': worker})
    if not scope.get('all_authors'):
        return [scope['author']]
    from ..conns import connect_database
    from .reports import bind_sql, fetch
    from .report_periods import PILOT_SQL
    from .subdivision_scope import sql_predicate
    sql, args = bind_sql('SELECT DISTINCT [АвторСделки] AS author FROM DataWH.motivation.ReportMotivationByDealAuthor WHERE '
        '[Подразделение] IN (@Subdivision) AND [ТипКоэф] IN (@TypeCoeff_) AND [Год] IN (@Years) AND ' + sql_predicate('[Подразделение]'),
        {'Subdivision': [branch], 'TypeCoeff_': [worker], 'Years': [year]})
    connection, cursor = connect_database('vm-dwh', 'DataWH')
    try:
        connection.timeout = 30
        from .manager_detail import unallocated_author
        names={str(row['author']).strip() for row in fetch(cursor, sql, args) if row.get('author') and str(row['author']).strip() and not unallocated_author(row['author'])}
        from ..models import SalesEmployee,PremiumDistribution
        if worker=='Продажи':names.update(SalesEmployee.objects.filter(subdivision__subdivision_key=branch).values_list('full_name',flat=True))
        for batch in PremiumDistribution.objects.filter(subdivision__subdivision_key=branch,year=year,state='completed'):
            names.update(r['author'] for r in batch.rows if r['kind']==worker and r['author'])
        return sorted(names)
    finally:
        connection.close()

