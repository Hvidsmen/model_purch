"""Durable, manually launched shareholder scenarios; only local temp SQL writes."""
from datetime import date,datetime,timedelta
from decimal import Decimal
from pathlib import Path
from uuid import UUID,uuid4
import json,logging,os,re,subprocess,sys
from time import monotonic
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction,close_old_connections
from django.utils import timezone
from ..models import ShareholderCalculation,ShareholderSnapshot
from .shareholder_allocation import author_weights
from .shareholder_sql import private_sql,temporary_tables,fingerprint
from . import shareholder_regions as regions
from .main_worker import identity

logger=logging.getLogger(__name__)
from .shareholder_original_rules import RULE,enabled,performance_sql as original_performance_sql


def serial(value):
    if isinstance(value,dict):return {str(k):serial(v) for k,v in value.items()}
    if isinstance(value,(list,tuple)):return [serial(v) for v in value]
    if isinstance(value,(Decimal,date,datetime,UUID)):return str(value)
    if isinstance(value,(bytes,bytearray,memoryview)):return bytes(value).hex()
    return value


@transaction.atomic
def create(configuration,user):
    from .calculation_jobs import calculation_command
    job=configuration['source_job']
    calculation_command(job,locked=False,include_separate=False)
    parameters={key:str(getattr(job,key)) for key in ('fact_year','plan_version','quarter_share','year_share','payout_threshold')}
    from .version_thresholds import timeline
    from .individual_rules import frozen as individual_frozen
    from .planning_group_rules import frozen
    from .fao_review import vector
    return ShareholderCalculation.objects.create(name=configuration['name'],as_of=configuration['as_of'],scenario=configuration['scenario'],
        quarters=sorted(int(v) for v in configuration['quarters']),threshold_percent=0,source_job=job,created_by=user,
        configuration={**parameters,'author_allocation':'original-v1','fao_reviews':vector(job.fact_year),'payout_threshold_timeline':timeline(),'rule':RULE,'source_job_key':str(job.key),
            'regional_rule':regions.RULE,'regional_gate_version':regions.GATE_VERSION,'regional_rates':regions.approved_rates(),'planning_group_rules':frozen(),'individual_rules':individual_frozen(),
            'forecast_usd_rub':str(configuration['forecast_usd_rub']) if configuration.get('forecast_usd_rub') is not None else None})


def launch(run):
    directory=Path(settings.BASE_DIR)/'.local'/'shareholder-runs'
    env={**os.environ,'DJANGO_SETTINGS_MODULE':settings.SETTINGS_MODULE,'PYTHONUTF8':'1','PYTHONIOENCODING':'utf-8'}
    kwargs={'creationflags':subprocess.CREATE_NO_WINDOW|subprocess.CREATE_NEW_PROCESS_GROUP} if os.name=='nt' else {'start_new_session':True}
    try:
        directory.mkdir(parents=True,exist_ok=True)
        with (directory/(str(run.pk)+'.log')).open('ab') as log:
            process = subprocess.Popen([sys.executable,'-X','faulthandler',str(Path(settings.BASE_DIR)/'manage.py'),'run_shareholder_calculation','--run',str(run.pk)],cwd=settings.BASE_DIR,env=env,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,close_fds=True,**kwargs)
    except Exception:
        logger.exception('Shareholder worker launch failed: %s',run.pk)
        ShareholderCalculation.objects.filter(pk=run.pk,state='queued').update(state='failed',error='Не удалось запустить отдельный процесс расчёта.',stage='Ошибка запуска',completed_at=timezone.now())
        return
    if run.main_job_id:
        ShareholderCalculation.objects.filter(pk=run.pk, state='queued').update(
            metadata={**run.metadata, **identity(process.pid)})


def progress(run,text):
    run.stage = text
    run._dataset = None
    changes = {'stage': text}
    if run.main_job_id:
        # Keep the checkpoint and its timestamp in the same conditional write.
        changes['metadata'] = {**run.metadata, 'progress_at': int(timezone.now().timestamp())}
    ShareholderCalculation.objects.filter(pk=run.pk,state='running').update(**changes)


def scenario_label(run, mode):
    if run.main_job_id:
        title = 'Основной расчёт 2026'
        if run.scenario == 'separate':
            title += ' · вариант 1 из 2' if mode == 'combined' else ' · вариант 2 из 2'
        return title
    return 'Москва + ТТ' if mode == 'combined' else 'Москва и ТТ раздельно'


_DATASETS = {
    'forecast_history':'История скидок', 'mapping':'Распределение по авторам',
    'policy_plan_shares':'Доли плана', 'policy_rates':'Ставки политиков',
    'policy_defaults':'Базовые настройки политиков',
    'forecast_plan':'Прогноз', 'deals':'Сделки', 'partners':'Партнёры',
    'basis':'База расчёта', 'execution':'Выполнение плана', 'eligibility':'Условия выплаты',
    'report':'Премии', 'perf':'Показатели', 'dept':'Подразделения',
    'dept_dpp':'ДПП', 'dept_heat':'Отопление', 'annual':'Годовая часть',
}
_ROLES = {'pol':'Политики', 'sales':'Продажи', 'dir':'Директора', 'cur':'Кураторы'}


def save_query(run,cursor,mode,dataset,sql,args=(),kind=None):
    from .report_read_models import write
    prefix, _, role = dataset.rpartition('_')
    label = _DATASETS.get(prefix, dataset)
    if role in _ROLES:
        label += ' · ' + _ROLES[role]
    stage = f'{scenario_label(run, mode)} · {label}'
    running = run.state == 'running'
    if running:
        progress(run, stage + ' · получение данных')
    run._dataset = dataset
    started = last_update = monotonic()
    collect = dataset.startswith('report_') and run.scenario == 'combined'
    if collect:
        from .shareholder_reports import OPTION_FIELDS,period_code
        periods = set(map(str,run.quarters)) | {'5'}
    defer = getattr(run,'_defer_premium',False) and dataset.startswith('report_')
    cursor.execute(sql,*args) if args else cursor.execute(sql)
    fields=[column[0] for column in cursor.description]
    from django.db.models import Max
    previous=ShareholderSnapshot.objects.filter(calculation=run,mode=mode,dataset=dataset).aggregate(value=Max('sequence'))['value']
    sequence=previous+1 if previous is not None else 0;count=0
    while True:
        rows=cursor.fetchmany(500)
        if not rows:break
        payload=[]
        for row in rows:
            value=dict(zip(fields,row))
            if kind:value['ТипКоэф']=kind
            payload.append(serial(value))
            if collect:
                if period_code(value.get('КварталМотивации','')) in periods:
                    choices=getattr(run,'_report_options',None)
                    if choices is None:choices={key:set() for key in OPTION_FIELDS};run._report_options=choices
                    if value.get('АвторСделки') and value.get('Подразделение'):
                        if not hasattr(run,'_author_subdivisions'):run._author_subdivisions={}
                        run._author_subdivisions.setdefault(str(value['АвторСделки']),set()).add(str(value['Подразделение']))
                    for key,field in OPTION_FIELDS.items():
                        if value.get(field):choices[key].add(str(value[field]))
        chunk=ShareholderSnapshot.objects.create(calculation=run,mode=mode,dataset=dataset,sequence=sequence,payload=payload)
        if not defer:
            write(chunk, run=run)
        sequence+=1;count+=len(payload)
        now = monotonic()
        if running and (count == len(payload) or now - last_update >= 10):
            progress(run, f'{stage} · сохранено строк: {count:,} · {int(now-started)} с'.replace(',', ' '))
            run._dataset = dataset
            last_update = now
    elapsed = round(monotonic()-started, 3)
    if not hasattr(run, '_snapshot_times'):
        run._snapshot_times = []
    run._snapshot_times.append({'mode':mode, 'dataset':dataset, 'rows':count, 'seconds':elapsed})
    logger.info('Snapshot %s %s %s rows=%d elapsed=%.2fs', run.pk, mode, dataset, count, elapsed)
    if count and getattr(run,'_defer_premium',False):
        from .report_read_models import model_for
        if model_for(dataset):
            run._read_counts[dataset] = run._read_counts.get(dataset,0)+count
    run._dataset = None
    return count


def prepare_mapping(cursor,run):
    quarters=','.join(str(int(q)) for q in run.quarters)
    scope=regions.BRANCH_SQL if regions.enabled(run) else "N'Д-Москва',N'ТЕРМОТРЕЙД'"
    quarter_condition=('sub.SubdivisionName IN ('+regions.REGION_SQL+') OR ' if regions.enabled(run) else '')
    cursor.execute('''SELECT COUNT(*) FROM (SELECT SubdivisionKey FROM dbo.Subdivisions
 WHERE SubdivisionKey IN(SELECT SubdivisionKey FROM dbo.Subdivisions WHERE SubdivisionName IN('''+scope+''')) GROUP BY SubdivisionKey HAVING COUNT(*)>1) duplicates''')
    if cursor.fetchone()[0]:raise ValidationError('В справочнике повторяются ключи подразделений расчёта.')
    if run.configuration.get('author_allocation')=='original-v1':
        cursor.execute('CREATE TABLE #share_author_map(SourceBranch nvarchar(255) COLLATE DATABASE_DEFAULT,OriginalAuthor nvarchar(255) COLLATE DATABASE_DEFAULT,AssignedAuthor nvarchar(255) COLLATE DATABASE_DEFAULT,Weight_ decimal(38,24));')
        return []
    cursor.execute('''SELECT sub.SubdivisionName,COALESCE(LTRIM(RTRIM(s.[Даичи_АвторСделкиНаименование])),N''),
 SUM(CASE WHEN '''+quarter_condition+'''DATEPART(QUARTER,s.ClosedDealDate) IN ('''+quarters+''') THEN s.Price-s.AmountUSDIt_ITW+s.BallsOuterUSD ELSE 0 END)
 FROM motivation.PortalPreparedSales s JOIN dbo.Subdivisions sub ON sub.SubdivisionKey=s.Subdivision
 WHERE s.ClosedDealDate>=? AND s.ClosedDealDate<? AND sub.SubdivisionName IN('''+scope+''')
 AND EXISTS(SELECT 1 FROM dbo.Product p WHERE p.ProductCode=s.ProductCode AND p.[Тип номенклатуры]=N'Товар')
 AND EXISTS(SELECT 1 FROM dbo.Customer c WHERE c.CustomerKey=s.CustomerKey)
 GROUP BY sub.SubdivisionName,COALESCE(LTRIM(RTRIM(s.[Даичи_АвторСделкиНаименование])),N'')''',date(2026,1,1),run.as_of+timedelta(days=1))
    weights=author_weights(cursor.fetchall(),run.threshold_percent)
    cursor.execute('''CREATE TABLE #share_author_map(SourceBranch nvarchar(255) COLLATE DATABASE_DEFAULT,OriginalAuthor nvarchar(255) COLLATE DATABASE_DEFAULT,
 AssignedAuthor nvarchar(255) COLLATE DATABASE_DEFAULT,Weight_ decimal(38,24));''')
    if weights:cursor.executemany('INSERT INTO #share_author_map VALUES (?,?,?,?)',[(v['branch'],v['original'],v['assigned'],format(v['weight'],'.24f')) for v in weights])
    return weights


def execute(run,connector=None):
    from ..conns import connect_database
    from .manager_detail import grouped_sql
    from .motivation_performance import grouped_sql as performance_sql,department_sql
    from . import published_periods
    run._defer_premium = published_periods.supported(run)
    run._read_counts = {}
    connection=None
    locked=False
    try:
        progress(run,'Подключение и проверка общего подготовленного факта')
        connection,cursor=(connector or connect_database)('vm-dwh','DataWH');connection.autocommit=True;connection.timeout=1800
        cursor.execute("DECLARE @r int;EXEC @r=sys.sp_getapplock @Resource=N'PortalMotivationCalculation',@LockMode=N'Shared',@LockOwner=N'Session',@LockTimeout=0;SELECT @r, @@SPID;")
        session = cursor.fetchone()
        if run.main_job_id and len(session) > 1:
            run.metadata['sql_session_id'] = int(session[1])
        if session[0]<0:raise ValidationError('Сейчас идёт подготовка факта или общий расчёт. Повторите отдельное задание позже.')
        locked=True
        cursor.execute("SELECT r.RunId,r.CompletedAt,r.RowCount_ FROM motivation.PortalPreparedSalesActive a JOIN motivation.PortalPreparedSalesRun r ON r.RunId=a.RunId WHERE a.Id=1 AND r.State_=N'completed'")
        ready=cursor.fetchone()
        if not ready:raise ValidationError('Нет опубликованного подготовленного факта.')
        definitions={}
        for mode,name in [('combined','PortalCalcAll2026'),('separate','PortalCalcSeparate2026')]:
            if mode=='separate' and run.scenario!='separate':continue
            cursor.execute('SELECT OBJECT_DEFINITION(OBJECT_ID(?))','motivation.'+name)
            row=cursor.fetchone();definitions[mode]=row[0] if row else None
        if not definitions['combined']:raise ValidationError('Не установлено задание «Все кварталы 2026». Обновите его через Центр расчётов.')
        if regions.enabled(run):
            profiles={regions.uses_native_key_functions(value) for value in definitions.values()}
            if len(profiles)!=1:raise ValidationError('Установленные процедуры используют разные ключи коэффициентов. Обновите задания расчёта 2026 перед новым запуском.')
            regions.install_rates(cursor,run,definitions['combined'])
        from .planning_group_rules import install as install_group_rules
        install_group_rules(cursor,run.configuration.get('planning_group_rules',[]))
        from .individual_rules import install as install_individual
        install_individual(cursor,run.configuration.get('individual_rules',[]))
        progress(run,'Проверка исходных авторов' if run.configuration.get('author_allocation')=='original-v1' else 'Определение долей авторов по исходным подразделениям')
        weights=prepare_mapping(cursor,run)
        cursor.execute('''CREATE TABLE #share_parameters(FactYear int,PlanVersion nvarchar(500),QuarterShare decimal(9,8),YearShare decimal(9,8),PayoutThreshold decimal(9,8),Cutoff date);''')
        config=run.configuration
        from .version_thresholds import prepare_shareholder
        prepare_shareholder(cursor,config.get('payout_threshold_timeline',[]))
        cursor.execute('INSERT INTO #share_parameters VALUES (?,?,?,?,?,?)',2026,config['plan_version'],str(Decimal(config['quarter_share'])/100),str(Decimal(config['year_share'])/100),config['payout_threshold'],run.as_of+timedelta(days=1))
        metadata={'manager_correction_mode':'legacy' if any('#portal_manager_correction' in str(v).casefold() for v in definitions.values()) else 'period-unified-v1','rule':config.get('rule','shareholder-asof-2026-v1'),'prepared_run':str(ready[0]),'prepared_at':str(ready[1]),'prepared_rows':ready[2],
                  'procedure_hashes':{},'counts':{},'redistribution':'none-original-authors-v1' if config.get('author_allocation')=='original-v1' else 'separate-original-subdivision-before-coefficients',
                  'turnover_basis':'Price - AmountUSDIt_ITW + BallsOuterUSD; signed; selected quarters through as_of',
                  'closed_deals_version':'closed-deals-v1',
                  'quarter_rule':('Q1 always paid; Q2 eligibility Q1+Q2; Q3 Q3; Q4 and year Q1–Q4; annual contributions Q1–Q4; year-end catch-up' if enabled(run) else 'I–III separate if selected; IV and annual Moscow+TT combined')}
        if regions.enabled(run):
            metadata.update(regional_rule=regions.RULE,regional_gate_version=regions.gate_version(run),branches=list(regions.BRANCHES),regional_plan_basis='positive named original-author turnover through cutoff; per subdivision' if config.get('author_allocation')=='original-v1' else 'all 2026 through cutoff, after reassignment; per subdivision',regional_rate_source='approved portal versions frozen at creation')
        from .plan_premium_forecast import VERSION as FORECAST_VERSION
        progress(run,'Сохранение статистики ступеней скидки за 2025 год для прогноза')
        from .sql_plan_forecast import prepare_history,projection,VERSION as SQL_FORECAST_VERSION
        cursor.execute(prepare_history())
        save_query(run,cursor,'combined','forecast_history','SELECT * FROM #share_forecast_history')
        metadata['forecast_materialized_version']=SQL_FORECAST_VERSION
        metadata['plan_forecast_version']=FORECAST_VERSION
        for mode,definition in definitions.items():
            batch=private_sql(definition,mode,run.pk,original_rules=enabled(run),regional_policy=regions.enabled(run),regional_gates=regions.gate_version(run),original_authors=config.get('author_allocation')=='original-v1',planning_groups=any(v['rules'] for v in run.configuration.get('planning_group_rules',[])),missing_plan_actual=True)
            if run.configuration.get('individual_rules'):
                from .individual_rules import patch as patch_individual,TEMP as INDIVIDUAL_TEMP
                batch=patch_individual(batch,table=INDIVIDUAL_TEMP)
            from .version_thresholds import patch as patch_thresholds,TABLE as THRESHOLD_TABLE
            if config.get('payout_threshold_timeline'):batch=patch_thresholds(batch,table='#share_payout_thresholds',required=True)
            batch=batch.replace(THRESHOLD_TABLE,'#share_payout_thresholds')
            if config.get('payout_threshold_timeline'):
                from .version_thresholds import date_expression
                for expression in {date_expression(p) for p in (None,1,2,3,4,5)}:
                    batch=batch.replace(expression,f'CASE WHEN {expression}>=@ShareCutoff THEN DATEADD(day,-1,@ShareCutoff) ELSE {expression} END')
            for name in temporary_tables(batch):
                if name in ('#share_parameters','#share_author_map','#share_payout_thresholds'):continue
                cursor.execute("IF OBJECT_ID('tempdb.."+name+"') IS NOT NULL DROP TABLE "+name)
            title = scenario_label(run, mode)
            action = 'Расчёт по исходным авторам' if config.get('author_allocation')=='original-v1' else 'Перераспределение и пересчёт премий'
            progress(run, f'{title} · {action}')
            cursor.execute(batch)
            prepared=None
            while True:
                if cursor.description and cursor.description[0][0]=='SharePreparedRun':prepared=str(cursor.fetchone()[0])
                if not cursor.nextset():break
            if prepared!=str(ready[0]):raise ValidationError('Во время расчёта изменился подготовленный факт. Результаты не опубликованы.')
            if regions.enabled(run) and mode=='combined':
                save_query(run,cursor,mode,'policy_plan_shares','SELECT * FROM #share_plan_weights')
                save_query(run,cursor,mode,'policy_rates','SELECT * FROM #share_region_coefficients')
                save_query(run,cursor,mode,'policy_defaults','SELECT * FROM #share_region_defaults')
            metadata['procedure_hashes'][mode]=fingerprint(definition)
            progress(run, f'{title} · Сохранение отчётов')
            counts={}
            for dataset in ('report','performance','department','annual','eligibility'):counts[dataset]=0
            # Store all coefficient kinds without multiplying different bases together.
            for kind in ('Политики','Продажи','Директора'):
                source="SELECT * FROM #share_report WHERE LTRIM(RTRIM([ТипКоэф]))=N'"+kind+"'"
                # Sequence keys are per dataset, so each kind has its own named dataset.
                tag={'Политики':'pol','Продажи':'sales','Директора':'dir'}[kind]
                save_query(run,cursor,mode,'forecast_plan_'+tag,projection(batch,kind,mode,config.get('forecast_usd_rub')))
                from .shareholder_deals import snapshot_sql
                save_query(run,cursor,mode,'deals_'+tag,snapshot_sql(kind))
                from .partner_premium_sql import snapshot_sql as partner_sql
                save_query(run,cursor,mode,'partners_'+tag,partner_sql(kind,mode,enabled(run)))
                from .report_basis import queries as basis_queries
                basis_sql,execution_sql=basis_queries(kind)
                save_query(run,cursor,mode,'basis_'+tag,basis_sql)
                save_query(run,cursor,mode,'execution_'+tag,execution_sql)
                eligibility_count=0
                if enabled(run):
                    eligibility_count=save_query(run,cursor,mode,'eligibility_'+tag,"SELECT * FROM #share_eligibility WHERE LTRIM(RTRIM([ТипКоэф]))=N'"+kind+"'")
                report_count=save_query(run,cursor,mode,'report_'+tag,grouped_sql(source),kind=kind)
                if enabled(run) and report_count and not eligibility_count:
                    raise ValidationError('Не сохранено годовое условие выплаты акционеров. Результаты не опубликованы.')
                counts['report']+=report_count;counts['eligibility']+=eligibility_count
                query=performance_sql(source,coefficient_type=kind).replace('DataWH.motivation.PlanFactAll2026','#share_plan_fact')
                if enabled(run):query=original_performance_sql(query)
                if regions.enabled(run) and kind=='Политики':query=regions.performance_sql(query,gate_version=regions.gate_version(run))
                counts['performance']+=save_query(run,cursor,mode,'perf_'+tag,query,kind=kind)
                query=department_sql(source).replace('DataWH.motivation.PlanFactAll2026','#share_plan_fact')
                if enabled(run):query=original_performance_sql(query)
                counts['department']+=save_query(run,cursor,mode,'dept_'+tag,query,kind=kind)
                from .department_slices import snapshot_sql as slice_sql
                for slice_name in ('dpp','heat'):
                    slice_query=slice_sql(source,slice_name)
                    if enabled(run):slice_query=original_performance_sql(slice_query)
                    save_query(run,cursor,mode,'dept_'+slice_name+'_'+tag,slice_query,kind=kind)
                counts['annual']+=save_query(run,cursor,mode,'annual_'+tag,"SELECT * FROM #share_annual WHERE LTRIM(RTRIM([ТипКоэф]))=N'"+kind+"'")
            # Redistribution is identical in both modes; keep one transaction audit.
            counts['mapping']=counts['deals']=0
            if mode=='combined':
                counts['mapping']=save_query(run,cursor,mode,'mapping','SELECT * FROM #share_map')
                counts['deals']=save_query(run,cursor,mode,'deals','''SELECT ShareSourceBranch AS SourceBranch,ShareSourceRow AS SourceRow,
     ShareOriginalAuthor AS OriginalAuthor,[Даичи_АвторСделкиНаименование] AS AssignedAuthor,ShareWeight AS Weight_,
     s.ClosedDealDate AS ClosedDate,s.DocumentNumber,s.ProductCode,
     p.PlanningGroupSalesErp AS [ГруппаПлановПродаж],
     CASE WHEN p.PlanningGroupSalesErp IN(N'1. RAC',N'2. VRF',N'3. PROF') THEN p.GroupERP ELSE N'' END AS [ГруппаТоваров],
     CASE WHEN p.GroupERP IN(N'Бытовые кондиционеры',N'Полупромышленные кондиционеры',N'Системы мульти-сплит',N'Системы VRF') THEN p.BrandName ELSE N'' END AS [Марка],
     Price-AmountUSDIt_ITW+BallsOuterUSD AS AllocatedUSD,
     (Price-AmountUSDIt_ITW+BallsOuterUSD)*PriceRUR/IIF(Price=0,1,Price) AS AllocatedRUB
     FROM #share_transformed s JOIN dbo.Product p ON p.ProductCode=s.ProductCode AND p.[Тип номенклатуры]=N'Товар'
     WHERE EXISTS(SELECT 1 FROM dbo.Customer c WHERE c.CustomerKey=s.CustomerKey)''')
            metadata['counts'][mode]=counts
        from .curator_sql import shareholder_snapshots
        curator_count=shareholder_snapshots(run,cursor,definitions['combined'],save_query)
        metadata['counts']['combined']['report']+=curator_count
        metadata['curator_rows']=curator_count
        metadata['snapshot_times'] = getattr(run, '_snapshot_times', [])
        metadata['snapshot_openjson'] = getattr(run, '_snapshot_openjson', False)
        from .partner_premium_sql import VERSION as PARTNER_VERSION
        metadata['partner_premium_version']=PARTNER_VERSION
        from .report_read_models import VERSION as READ_VERSION
        metadata['report_read_models_version']=READ_VERSION
        from .report_metrics import VERSION as METRICS_VERSION
        metadata['report_metrics_version']=METRICS_VERSION
        from .plan_execution import VERSION as EXECUTION_VERSION
        metadata['missing_plan_policy']=EXECUTION_VERSION
        from .department_slices import VERSION as SLICE_VERSION
        metadata['department_slices_version']=SLICE_VERSION
        if not any(item['report'] for item in metadata['counts'].values()):raise ValidationError('Расчёт не вернул строк. Пустой результат не подставлен.')
        if hasattr(run,'_report_options'):
            from .shareholder_reports import OPTIONS_KEY
            metadata[OPTIONS_KEY]={key:sorted(values) for key,values in run._report_options.items()}
            metadata[OPTIONS_KEY]['author_subdivisions']={author:sorted(getattr(run,'_author_subdivisions',{}).get(author,())) for author in metadata[OPTIONS_KEY]['author']}
        if run._defer_premium:
            progress(run,'Подготовка итогов сотрудников и сверка USD/RUB')
            metadata.update(published_periods.publish(run,metadata))
        progress(run,'Подготовка компактной таблицы коэффициентов')
        from .coefficient_report_store import build as build_coefficients,VERSION as COEFFICIENT_VERSION
        build_coefficients(run,metadata=metadata)
        metadata['coefficient_report_version']=COEFFICIENT_VERSION
        ShareholderCalculation.objects.filter(pk=run.pk,state='running').update(state='completed',stage='Готово · все отчёты используют один снимок',metadata=serial(metadata),completed_at=timezone.now())
    finally:
        if connection is not None:
            try:
                if locked:
                    cursor.execute("EXEC sys.sp_releaseapplock @Resource=N'PortalMotivationCalculation',@LockOwner=N'Session';")
            except Exception:
                logger.warning('Failed to release SQL lock for %s', run.pk, exc_info=True)
            finally:
                try:
                    connection.close()
                except Exception:
                    logger.warning('Failed to close SQL connection for %s', run.pk, exc_info=True)


def run_calculation(pk,connector=None):
    with transaction.atomic():
        run=ShareholderCalculation.objects.select_for_update().get(pk=pk)
        if run.state!='queued':raise ValidationError('Этот запуск уже принят в работу. Создайте новый расчёт.')
        run.state='running';run.started_at=timezone.now();run.stage='Запуск'
        if run.main_job_id:
            run.metadata.update(identity(os.getpid()), progress_at=int(run.started_at.timestamp()))
        run.save(update_fields=['state','started_at','stage','metadata'])
    try:execute(run,connector)
    except Exception as error:
        reference=uuid4().hex[:12]
        logger.exception('Shareholder calculation %s failed, reference %s',run.pk,reference)
        reason=' '.join(error.messages) if isinstance(error,ValidationError) else 'Подробности в журнале отдельного задания.'
        if not isinstance(error,ValidationError):
            from .planning_group_rules import missing_rate_message
            rate_reason=missing_rate_message(error)
            group_error=re.search(r"Не задан коэффициент группы:\s*([^'\"\r\n]{1,255})",str(error))
            if rate_reason:reason=rate_reason
            elif group_error:reason='Не задан коэффициент группы: '+group_error[1]+'. Заполните ставки или выберите другой способ подбора.'
            elif re.search(r'\(50071\)',str(error)):reason='Перераспределение не сохранило оборот USD/RUB. Результаты не опубликованы.'
            elif re.search(r'\(5008[234]\)',str(error)):reason='Не удалось проверить доли, сохранность плана или утверждённые коэффициенты Ростова/Питера. Результаты не опубликованы.'
            elif re.search(r'\(50081\)',str(error)):reason='Не найдены выгруженные ставки куратора. Проверьте назначения и выгрузку утверждённой версии.'
            elif re.search(r'\(50040\)',str(error)):reason='Нет совместимого подготовленного факта. Обновите подготовку в Центре расчётов.'
            else:
                from .calculation_failure import sql_reason
                reason = sql_reason(str(error)) or reason
        stage = 'Расчёт остановлен · ' + run.stage
        if getattr(run, '_dataset', None):
            stage += ' · ' + run._dataset
        ShareholderCalculation.objects.filter(pk=run.pk,state='running').update(state='failed',stage=stage[:200],error=reason+' Код: '+reference,completed_at=timezone.now())
        # Incomplete financial rows are never useful report data.
        from ..models import ShareholderPeriodRead
        ShareholderPeriodRead.objects.filter(calculation=run).delete()
        ShareholderSnapshot.objects.filter(calculation=run).delete()
    finally:close_old_connections()
