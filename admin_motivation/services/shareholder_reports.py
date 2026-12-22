"""Read one completed immutable scenario; never query mutable DWH result tables."""
from collections import defaultdict
from decimal import Decimal
from .version_thresholds import for_date
from django.core.exceptions import ValidationError
from django.urls import reverse
from .manager_detail import manager_detail_report
from .motivation_performance import presentation_rows, DEPARTMENT
from .reports_next import period_code

KINDS={'Политики':'pol','Продажи':'sales','Директора':'dir','Кураторы':'cur'}
TITLES={'today':'На сегодня','team':'Премии команды','mine':'Моя премия','detail':'Детальный расчёт','deals':'Факт закрытых сделок','registry':'Реестр','executive':'Обзор для генерального директора'}
ZERO=Decimal(0)
OPTION_FIELDS=dict(subdivision='Подразделение',author='АвторСделки',planning='ГруппаПлановПродаж',goods='ГруппаТоваров',brand='Марка')
OPTIONS_KEY='report_filter_options_v2'


def records(run,dataset,*,query=None,author=True,products=True,periods=None):
    from .shareholder_regions import enabled as regional_enabled,REGIONS
    from .shareholder_scope import current,TAGS,permits
    from .report_read_models import ready,model_for,records as indexed
    scope=current.get();kind=TAGS.get(dataset.rsplit('_',1)[-1])
    if scope is not None and kind is not None and kind not in scope.kinds:return
    def source():
        if ready(run) and model_for(dataset):
            yield from indexed(run,dataset,query,author=author,products=products,periods=periods)
        else:
            chunks=run.chunks.filter(dataset=dataset)
            if run.scenario=='combined' or dataset in ('mapping','deals') or dataset.endswith('_cur'):
                chunks=chunks.filter(mode='combined')
            for chunk in chunks.only('mode','payload').order_by('mode','sequence').iterator(chunk_size=16):
                from base.branch_aliases import observe
                for row in chunk.payload:
                    observe(row)
                    yield chunk.mode,row
    regional=regional_enabled(run)
    for chunk_mode,row in source():
        code=period_code(str(row.get('КварталМотивации','')))
        if dataset.startswith('annual_'):code=str(row.get('Квартал',''))
        mode='separate' if run.scenario=='separate' and code in '123' and code else 'combined'
        if dataset in ('mapping','deals','policy_plan_shares','policy_rates','policy_defaults') or dataset.endswith('_cur'):mode='combined'
        if regional and row.get('Подразделение') in REGIONS:mode='combined'
        if chunk_mode==mode and permits(row,dataset,run=run):yield row


def options(run):
    from django.core.cache import cache
    from .shareholder_scope import current
    restricted=current.get() is not None
    stored=run.metadata.get(OPTIONS_KEY) if run.state=='completed' and not restricted else None
    if isinstance(stored,dict) and isinstance(stored.get('author_subdivisions'),dict) and all(isinstance(stored.get(key),list) for key in OPTION_FIELDS):return stored
    cache_key=f'shareholder-options-v2:{run.pk}:{run.completed_at.isoformat()}' if run.state=='completed' and run.completed_at else None
    if cache_key and restricted:cache_key+=':scope:'+current.get().cache_identity()
    if cache_key:
        saved=cache.get(cache_key)
        if saved is not None:return saved
    values={key:set() for key in ('subdivision','author','planning','goods','brand')}
    fields=OPTION_FIELDS;author_subdivisions=defaultdict(set)
    from .report_read_models import ready,dimensions
    for tag in KINDS.values():
        indexed=ready(run)
        source=dimensions(run,'report_'+tag,list(OPTION_FIELDS),report_periods=True) if indexed else records(run,'report_'+tag)
        for row in source:
            if not indexed and period_code(row['КварталМотивации']) not in [*map(str,run.quarters),'5']:continue
            if row.get('АвторСделки') and row.get('Подразделение'):
                author_subdivisions[row['АвторСделки']].add(row['Подразделение'])
            for key,field in fields.items():
                if row.get(field):values[key].add(row[field])
    result={field:sorted(value) for field,value in values.items()}
    result['author_subdivisions']={author:sorted(author_subdivisions[author]) for author in result['author']}
    if cache_key:cache.set(cache_key,result,3600)
    if run.state=='completed' and not restricted:
        from ..models import ShareholderCalculation
        run.metadata={**run.metadata,OPTIONS_KEY:result}
        ShareholderCalculation.objects.filter(pk=run.pk,state='completed').update(metadata=run.metadata)
    return result


def selection(run,query):
    allowed=[*map(str,run.quarters),'5']
    periods=list(dict.fromkeys(query.getlist('period'))) or allowed
    kinds=list(dict.fromkeys(query.getlist('type'))) or list(KINDS)
    if any(v not in allowed for v in periods) or any(v not in KINDS for v in kinds):raise ValidationError('Недоступный период или вид мотивации.')
    if query.get('currency','USD') not in ('USD','RUB'):raise ValidationError('Выберите USD или RUB.')
    for field in ('subdivision','author','planning','goods','brand'):
        if len(query.getlist(field))>100 or any(len(v)>255 for v in query.getlist(field)):raise ValidationError('Слишком много значений фильтра.')
    return periods,kinds


def matches(row,query,*,author=True,products=True):
    fields={'subdivision':'Подразделение'}
    if author:fields['author']='АвторСделки'
    if products:fields.update(planning='ГруппаПлановПродаж',goods='ГруппаТоваров',brand='Марка')
    return all(not query.getlist(key) or row.get(field) in query.getlist(key) for key,field in fields.items())


def matcher(query,*,author=True,products=True):
    fields={'subdivision':'Подразделение'}
    if author:fields['author']='АвторСделки'
    if products:fields.update(planning='ГруппаПлановПродаж',goods='ГруппаТоваров',brand='Марка')
    filters=[(field,set(query.getlist(key))) for key,field in fields.items() if query.getlist(key)]
    return lambda row:all(row.get(field) in values for field,values in filters)


def filtered_performance(source,stored):
    """Match native personal_windows on the filtered product set; global bases stay whole."""
    dimensions=('Подразделение','Год','КварталМотивации','VariationCalculate')
    windows={};global_contexts=set()
    for row in source:
        context=tuple(str(row.get(key) or '') for key in dimensions)
        formula=row.get('VariationCalculate') or ''
        if formula=='Подразделение(Глобально)':
            global_contexts.add(context);continue
        planning=row.get('ГруппаПлановПродаж') if formula in ('Марка(Бренд)','Группа товаров','Группа планов продаж') else ''
        goods=row.get('ГруппаТоваров') if formula in ('Марка(Бренд)','Группа товаров') else ''
        brand=row.get('Марка') if formula=='Марка(Бренд)' else ''
        key=(*context,row.get('АвторСделки') or '',planning,goods,brand)
        values=windows.setdefault(key,[None,None])
        for index,field in enumerate(('СуммаПланUSD','СуммаОтгрузокUSD')):
            if row.get(field) is not None:
                value=Decimal(str(row[field]));values[index]=max(values[index],value) if values[index] is not None else value
    totals={}
    for key,values in windows.items():
        item=totals.setdefault(key[:5],{**dict(zip(dimensions,key[:4])),'ScopeAuthor':key[4],'Plan_':ZERO,'Fact_':ZERO})
        item['Plan_']+=values[0] or ZERO;item['Fact_']+=values[1] or ZERO
    result=list(totals.values())
    if global_contexts:result.extend(row for row in stored if tuple(str(row.get(key) or '') for key in dimensions) in global_contexts)
    return result


def data_for(run,query,*,detailed=True,defer_detail=False,forecast_audit=True,include_forecast=True,personal=False,include_minimum=False,include_slices=False,minimum_summary=False,include_products=True,include_lifetime_total=False,include_family_pay=False,team_user_id=None):
    if run.state!='completed':raise ValidationError('Результаты доступны только после успешного завершения всего задания.')
    periods,kinds=selection(run,query);currency=query.get('currency','USD')
    from .closing_coefficient import ReportMultipliers
    multipliers=ReportMultipliers(physical=True,mode=run.metadata.get('manager_correction_mode','legacy'))
    team_overview = (team_user_id is not None and not query.get('export') and not detailed
                     and not defer_detail and not personal and not include_lifetime_total
                     and include_minimum and minimum_summary and not include_forecast)

    if team_overview:
        # Page selection belongs to the view. All pages share the same totals
        # and employee detail links should not carry the team pagination.
        query = query.copy()
        for key in list(query):
            if key == 'page' or key.startswith('page_'):
                query.pop(key)

    def build():
        return _collect(run, query, periods, kinds, currency, multipliers, detailed, defer_detail,
                        personal, include_minimum, include_products, include_lifetime_total,
                        include_family_pay, team_overview)

    if team_overview:
        from .team_snapshot import read
        inputs = read(run, query, team_user_id, multipliers, build)
    else:
        inputs = build()
    (sections, rows, performance, department, coefficient_performance, lifetime_amounts,
     family_pay, missing_plan_requires_recalculation, original_rules) = inputs
    lifetime_total = None
    lifetime_breakdown = []
    if include_lifetime_total:
        from .shareholder_today import lifetime_rows
        lifetime_total = sum(lifetime_amounts.values(), ZERO)
        lifetime_breakdown = lifetime_rows(run, lifetime_amounts, lifetime_total)
    from .distribution_reporting import apply as apply_distribution
    from .distribution_sources import main_execution
    for kind in kinds:
        apply_distribution(rows,main_execution(run),kind,{'Currency':currency,'Subdivision':query.getlist('subdivision'),'DealAuthor':query.getlist('author')},periods,product_filtered=any(query.getlist(f) for f in ('planning','goods','brand')),shareholder_run=run)
    from .plan_premium_forecast import load as load_forecast,VERSION as FORECAST_VERSION
    forecast_rows=load_forecast(run,query,periods,kinds,audit=forecast_audit,cache_result=personal) if include_forecast else []
    from .plan_premium_forecast import load_minimum
    minimum_rows=load_minimum(run,query,periods,kinds,cache_result=True,compact=minimum_summary) if include_minimum else []
    from .department_slices import read as read_slices,VERSION as SLICE_VERSION
    slices = []
    if include_slices:
        def load_slices():
            return read_slices(run, query, periods, kinds, rows)
        if team_overview:
            # Distribution can add people and therefore new branch/period pairs.
            contexts = tuple(dict.fromkeys((r['subdivision'], r['code'], r['period']) for r in rows))
            slices = read(run, query, team_user_id, multipliers, load_slices, slice_contexts=contexts)
        else:
            slices = load_slices()
    return {'missing_plan_requires_recalculation':missing_plan_requires_recalculation,'family_pay':family_pay,'lifetime_total':lifetime_total,
        'lifetime_breakdown':lifetime_breakdown,'minimum_plan_requested':include_minimum,'department_slice_plan_fact':slices,'department_slices_available':run.metadata.get('department_slices_version')==SLICE_VERSION,'minimum_plan_rows':minimum_rows,'hide_plan_targets':not include_forecast,'plan_forecast_rows':forecast_rows,'plan_forecast_available':run.metadata.get('forecast_materialized_version')=='sql-plan-forecast-v1',
        'forecast_usd_rub':run.configuration.get('forecast_usd_rub'),'shareholder_forecast':True,'original_rules':original_rules,'rows':rows,'sections':sections,'plan_fact':performance,'coefficient_plan_fact':coefficient_performance,'department_plan_fact':department,'kinds':kinds,
        'has_unallocated':any(row['unallocated'] for row in rows),'total':sum((row['total'] for row in rows),ZERO),
        'currency':currency,'payout_threshold_year':2026,'payout_threshold_as_of':str(run.as_of),'payout_threshold_timeline':run.configuration.get('payout_threshold_timeline',[]),'payout_threshold':for_date(run.configuration.get('payout_threshold_timeline',[]),run.as_of,run.configuration['payout_threshold'])}


def _collect(run, query, periods, kinds, currency, multipliers, detailed, defer_detail,
             personal, include_minimum, include_products, include_lifetime_total,
             include_family_pay, team_overview):
    from .shareholder_original_rules import enabled,attach
    original_rules=enabled(run)
    from . import report_metrics, published_periods
    product_filters = any(query.getlist(k) for k in ('planning','goods','brand','channel','partner'))
    sql_metrics = run.scenario == 'combined' and report_metrics.active(run)
    compact = sql_metrics and not detailed and not defer_detail
    matching=matcher(query);personal_matching=matcher(query,products=False)
    sections=[];rows=[];performance=[];department=[];coefficient_performance=[]
    lifetime_amounts = defaultdict(Decimal) if include_lifetime_total else None
    family_pay=defaultdict(lambda: ZERO) if include_lifetime_total and include_family_pay else None
    missing_plan_requires_recalculation=False
    show_plan_details = personal and include_family_pay
    product_periods = periods
    if show_plan_details:
        from .shareholder_today import employee_plans, plan_window
        product_periods = set(periods).union(*(plan_window(code, original_rules) for code in periods))
    for kind in kinds:
        tag=KINDS[kind]
        prepared = published_periods.ready(run, tag)
        frozen_products = published_periods.frozen_products(run, tag)
        use_periods = prepared and not product_filters
        search=query.get('search','').strip().casefold()
        # Annual catch-up needs all periods for the selected identity/products.
        # Department performance still needs all authors/products in the branch.
        from .shareholder_scope import execution_basis,current
        scope=current.get()
        branches=set(query.getlist('subdivision'))
        from .report_read_models import ready as indexed_ready
        indexed_run=indexed_ready(run)
        if indexed_run:
            raw = None
            if use_periods:
                raw = published_periods.read(run,tag,query)
            elif compact and not prepared and not frozen_products:
                raw = report_metrics.compact_inputs(run, 'report_'+tag, query)
            if raw is None:
                raw=list(records(run,'report_'+tag,query=query,products=prepared))
            basis=None
            with execution_basis():
                basis_inputs=list(records(run,'basis_'+tag,query=query,author=False,products=False))
        elif scope is not None:
            with execution_basis():
                basis=[row for row in records(run,'report_'+tag,query=query,author=False,products=False)
                       if not branches or row.get('Подразделение') in branches]
            raw=[row for row in basis if scope.permits(row,'report_'+tag,run=run)]
        else:
            raw=[row for row in records(run,'report_'+tag,query=query,author=False,products=False)
                 if not branches or row.get('Подразделение') in branches]
            basis=raw
        # A product selection narrows pay, never the employee's target base.
        personal_base = raw
        if prepared and not use_periods and raw:
            base_query = query.copy()
            for field in ('planning','goods','brand','channel','partner'):
                base_query.pop(field,None)
            personal_base = published_periods.read(run,tag,base_query)
        # Summary screens never consume detailed execution rows.
        selected=[row for row in raw if matching(row) and (not search or search in str(row.get('АвторСделки') or '').casefold())]
        from .plan_execution import VERSION as EXECUTION_VERSION
        if run.metadata.get('missing_plan_policy')!=EXECUTION_VERSION:
            missing_plan_requires_recalculation|=any(period_code(row.get('КварталМотивации')) in ('2','3','4','5') and not Decimal(str(row.get('СуммаПланUSD') or 0)) and Decimal(str(row.get('СуммаОтгрузокUSD') or 0))!=0 for row in selected)
        if personal and not selected:continue
        source=None
        if detailed or defer_detail:
            contexts={(r.get('Подразделение'),r.get('Год')) for r in selected}
            performance_raw=records(run,'execution_'+tag,query=query,author=False,products=False,periods=periods) if indexed_run else raw
            performance_source=[row for row in performance_raw if period_code(row['КварталМотивации']) in periods
                                and (not personal or (row.get('Подразделение'),row.get('Год')) in contexts)]
            # Execution reads only plan/fact columns; CEO premium multipliers do
            # not affect these inputs. Keep all authors in the visible branches.
            source=performance_source if personal else multipliers.apply(performance_source)
        from .coefficient_totals import performance as coefficient_totals
        selected_performance=coefficient_totals(selected,kind,periods,original_rules=original_rules)
        coefficient_performance.extend(selected_performance)
        same_basis=not indexed_run and len(selected)==len(basis)  # selected is a subset of the permitted branch basis.
        if original_rules and not prepared and not frozen_products:
            identities={(r.get('Подразделение'),r.get('АвторСделки'),r.get('Год')) for r in selected}
            eligibility=(r for r in records(run,'eligibility_'+tag,query=query,products=False)
                         if (r.get('Подразделение'),r.get('АвторСделки'),r.get('Год')) in identities)
            selected=attach(selected,eligibility,curator=tag=='cur')
        amounts = None
        if include_lifetime_total:
            # Reuse the already authorized, product-filtered source. Do not
            # fetch the snapshot again or build an all-period product tree.
            all_codes={*map(str,run.quarters),'5'}
            all_filtered=multipliers.apply([dict(row,ТипКоэф=kind) for row in selected if period_code(row['КварталМотивации']) in all_codes])
            from .first_quarter_inputs import normalize
            from .manager_detail import period_motivation_summary
            if sql_metrics and not use_periods and all_filtered:
                amounts = report_metrics.payments(run, 'report_'+tag, query, all_codes, kind, currency, all_filtered, multipliers)
            lifetime_summary = period_motivation_summary(
                amounts if amounts is not None else normalize(all_filtered), currency, people_only=True)
            if amounts is not None:
                amounts = [row for row in amounts if row['code'] in periods]
            if family_pay is not None:
                from .today_average_rates import add_premiums
                products_for_pay = all_filtered
                if use_periods:
                    # Published person totals lack the product dimension. Sum in SQL
                    # when available, falling back only to scoped frozen products.
                    products_for_pay = report_metrics.payments(
                        run, 'report_'+tag, query, all_codes, kind, currency,
                        all_filtered, multipliers, by_planning=True) if sql_metrics else None
                    if products_for_pay is None:
                        source_products = records(run, 'report_'+tag, query=query, periods=all_codes)
                        products_for_pay = multipliers.apply([
                            dict(r, ТипКоэф=kind) for r in source_products
                            if period_code(r['КварталМотивации']) in all_codes and matching(r)
                            and (not search or search in str(r.get('АвторСделки') or '').casefold())])
                add_premiums(family_pay, products_for_pay, currency, original_rules)
            codes = [period_code(column['label']) for column in lifetime_summary['columns']]
            for item in lifetime_summary['rows']:
                has_year = False
                for code, amount in zip(codes, item['values']):
                    if amount is not None:
                        lifetime_amounts[code] += amount
                        if code == '5':
                            has_year = True
                # Only the actual annual payment includes the eligible catch-up.
                if original_rules and has_year:
                    lifetime_amounts['catchup'] += item['remainder']
            filtered=[row for row in all_filtered if period_code(row['КварталМотивации']) in periods]
        else:
            filtered=multipliers.apply([dict(row,ТипКоэф=kind) for row in selected if period_code(row['КварталМотивации']) in periods])

        period_rows = filtered
        plan_rows = selected
        if use_periods and (detailed or defer_detail):
            # Include the execution window for the popover only. The lifetime,
            # weights, threshold history and annual catch-up are already frozen.
            amounts = period_rows
            products = records(run,'report_'+tag,query=query,periods=product_periods)
            if show_plan_details:
                plan_rows = [r for r in products if matching(r) and
                             (not search or search in str(r.get('АвторСделки') or '').casefold())]
                products = (r for r in plan_rows if period_code(r['КварталМотивации']) in periods)
            filtered = multipliers.apply([dict(r,ТипКоэф=kind) for r in products if matching(r)
                                          and (not search or search in str(r.get('АвторСделки') or '').casefold())])
        if sql_metrics and not use_periods and filtered and not include_lifetime_total:
            amounts = report_metrics.payments(run, 'report_'+tag, query, periods, kind, currency, filtered, multipliers)
        if detailed and not defer_detail:
            data=manager_detail_report(filtered,currency,performance_rows=source,include_products=include_products,summary_rows=amounts)
        else:
            from .manager_detail import period_motivation_summary
            data={'period_summary':period_motivation_summary(amounts if amounts is not None else filtered,currency,people_only=team_overview),'currency':currency}
            if defer_detail:
                data.update(_source_rows=filtered,_performance_rows=source,_deferred_detail=True)
        from .shareholder_regions import enabled as regional_enabled,REGIONS
        if detailed and not defer_detail and kind=='Политики' and regional_enabled(run):
            personal_source=[row for row in personal_base if personal_matching(row) and (not search or search in str(row.get('АвторСделки') or '').casefold())]
            if personal_source and all(row.get('Подразделение') in REGIONS for row in personal_source):
                from .shareholder_personal_targets import targets
                if prepared:
                    personal_source=[{**r,**r['_personal_inputs']} for r in personal_source]
                data['personal_plan_targets']=targets(personal_source,periods)
        # Execution figures are already computed for each period. Keep the
        # full premium, basis and annual history for catch-up calculations.
        performance_reader = published_periods.windows if use_periods else filtered_performance
        # Team cards use coefficient totals, not per-product formula windows.
        perf=[] if team_overview else performance_reader(period_rows,records(run,'perf_'+tag,query=query,author=False,products=False,periods=periods))
        if not filtered:
            dept=[]
        else:
            contexts={(r['Подразделение'],str(r['Год']),r['КварталМотивации']) for r in filtered}
            dept=[row for row in records(run,'dept_'+tag,query=query,author=False,products=False,periods=periods) if (row['Подразделение'],str(row['Год']),row['КварталМотивации']) in contexts]
        if indexed_run:
            from .report_basis import performance as basis_performance
            data['coefficient_performance']=basis_performance(basis_inputs,kind,periods,original_rules=original_rules)
        else:
            data['coefficient_performance']=([dict(row) for row in selected_performance] if same_basis
                                             else coefficient_totals(basis,kind,periods,original_rules=original_rules))
        if show_plan_details:
            data['employee_plans'] = {code: employee_plans(plan_rows, code, original_rules) for code in periods}
        if include_lifetime_total:data['_average_rate_rows']=all_filtered
        data['motivation_performance']=perf;data['department_performance']=dept
        performance.extend(presentation_rows(perf,kind));department.extend(presentation_rows(dept,DEPARTMENT))
        sections.append({'kind':kind,'data':data})
        annual=defaultdict(lambda:ZERO)
        annual_source = report_metrics.annual_rows(run, 'annual_'+tag, query) if compact else None
        if annual_source is None:
            annual_source = [row for row in records(run,'annual_'+tag,query=query) if matching(row)]
        annual_source = multipliers.apply(annual_source)
        if team_overview:
            from .team_premium_rules import annual_totals
            data['_annual_totals'] = annual_totals(annual_source, currency)
        elif include_minimum:
            data['_annual_rows']=annual_source
        for row in annual_source:
            annual[(row.get('Подразделение') or '—',row.get('АвторСделки') or '—',str(row['Квартал']))]+=Decimal(str(row.get('AnnualRUB' if currency=='RUB' else 'AnnualUSD') or 0))
        potential=defaultdict(lambda:ZERO)
        for row in period_rows:
            potential[(row.get('Подразделение') or '—',row.get('АвторСделки') or '—',period_code(row['КварталМотивации']))]+=Decimal(str(row.get('PotentialCatchup'+currency) or 0))
        from .detail_summary_breakdown import catchup_by_author
        bonus_quarters=catchup_by_author(period_rows,currency)
        from .zero_premium_reasons import Reasons
        if use_periods:
            zero_reasons=published_periods.PreparedReasons(selected,currency)
        else:
            reason_source = [r for r in personal_base if personal_matching(r)] if personal else personal_base
            zero_reasons=Reasons(run,kind,reason_source,selected,presentation_rows(dept,DEPARTMENT),data['coefficient_performance'],currency)
        summary=data['period_summary']
        for item in summary['rows']:
            for index,column in enumerate(summary['columns']):
                amount=item['values'][index]
                if amount is None:continue
                code=period_code(column['label'])
                target=query.copy();target.pop('export',None);target.pop('audit',None)
                target.setlist('period',[code]);target.setlist('type',[kind]);target.setlist('author',[item['author']]);target.setlist('subdivision',[item['subdivision']])
                bonus=item['remainder'] if original_rules and code=='5' else ZERO
                rows.append({'subdivision':item['subdivision'],'author':item['author'],'unallocated':item.get('unallocated',False),
                    'zero_reasons':zero_reasons.get(item['subdivision'],item['author'],run.configuration.get('fact_year',2026),code,amount),
                    'failed_conditions':zero_reasons.failures_for(item['subdivision'],item['author'],run.configuration.get('fact_year',2026),code),
                    'kind':kind,'period':column['label'],'code':code,'amount':amount,'bonus':bonus,'total':amount+bonus,'currency':currency,
                    'potential_bonus':potential[(item['subdivision'],item['author'],code)],
                    'bonus_quarters':bonus_quarters.get((item['subdivision'],item['author']),{}) if code=='5' else {},
                    'possible':item.get('possible_values',[None]*len(summary['columns']))[index],
                    'annual_accrual':annual[(item['subdivision'],item['author'],code)] if code in '1234' else sum((annual[(item['subdivision'],item['author'],quarter)] for quarter in '1234'),ZERO),
                    'detail_url':reverse('motivation_shareholder_report',args=[run.pk,'detail'])+'?'+target.urlencode()})
    return (sections, rows, performance, department, coefficient_performance, lifetime_amounts,
            family_pay, missing_plan_requires_recalculation, original_rules)


def macro_rows(ledger,periods):
    groups={}
    for row in ledger['rows']:
        key=(row['subdivision'],row['kind'])
        item=groups.setdefault(key,{'subdivision':key[0],'kind':key[1],'values':{code:{'possible':ZERO,'total':ZERO,'bonus':ZERO,'potential_bonus':ZERO,'amount':ZERO,'label':'Год' if code=='5' else code+' квартал','code':code,'_annual_rows':[]} for code in periods},'possible':ZERO,'total':ZERO})
        item['values'][row['code']]['possible']+=row['possible'] or ZERO;item['values'][row['code']]['total']+=row['total']
        for field in ('amount','bonus','potential_bonus'):item['values'][row['code']][field]+=row.get(field,ZERO)
        item['values'][row['code']]['_annual_rows'].append(row)
        item['possible']+=row['possible'] or ZERO;item['total']+=row['total']
    from .annual_accrual import total as annual_total
    for item in groups.values():
        item['cells']=[item['values'][code] for code in periods]
        for cell in item['cells']:
            cell['annual_accrual']=annual_total(cell.pop('_annual_rows'))
    return sorted(groups.values(),key=lambda v:(v['subdivision'],v['kind']))


def audit_rows(run,query):
    """Physical source branch remains visible even in the combined scenario."""
    periods,_=selection(run,query)
    for row in records(run,'deals'):
        day=str(row['ClosedDate'])[:10];quarter=str((int(day[5:7])-1)//3+1)
        if quarter not in periods and '5' not in periods:continue
        if query.get('start') and day<query['start']:continue
        if query.get('end') and day>query['end']:continue
        if query.getlist('author') and row['AssignedAuthor'] not in query.getlist('author'):continue
        if query.get('search','').strip().casefold() not in str(row['AssignedAuthor'] or '').casefold():continue
        branch=row['SourceBranch']
        if branch in ('Д-Москва','ТЕРМОТРЕЙД') and (run.scenario=='combined' or quarter=='4'):branch='Д-Москва'
        if query.getlist('subdivision') and branch not in query.getlist('subdivision'):continue
        fields={'planning':'ГруппаПлановПродаж','goods':'ГруппаТоваров','brand':'Марка'}
        if any(query.getlist(key) and row.get(field) not in query.getlist(key) for key,field in fields.items()):continue
        yield row
