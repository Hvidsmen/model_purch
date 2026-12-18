"""One durable main-snapshot job; SQL source and Moscow job stay independent."""
from datetime import date
from zoneinfo import ZoneInfo
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from ..models import MainCalculationJob, ShareholderCalculation
from . import shareholder_runner as runner


def prepared_token(connector=None):
    from ..conns import connect_database
    connection,cursor=(connector or connect_database)('vm-dwh','DataWH')
    locked=False
    try:
        connection.timeout=15
        # Do not consume a trigger while preparation or a dependent Agent job runs.
        cursor.execute("DECLARE @r int; EXEC @r=sys.sp_getapplock @Resource=N'PortalMotivationCalculation',@LockMode=N'Shared',@LockOwner=N'Session',@LockTimeout=0; SELECT @r;")
        if cursor.fetchone()[0]<0:return None
        locked=True
        cursor.execute("SELECT r.RunId FROM motivation.PortalPreparedSalesActive a JOIN motivation.PortalPreparedSalesRun r ON r.RunId=a.RunId WHERE a.Id=1 AND r.State_=N'completed' AND NOT EXISTS (SELECT 1 FROM msdb.dbo.sysjobactivity x JOIN msdb.dbo.sysjobs j ON j.job_id=x.job_id WHERE j.name IN (N'PortalMotivation_PrepareSales_Daily',N'PortalMotivation_PrepareSales') AND x.session_id=(SELECT MAX(session_id) FROM msdb.dbo.syssessions) AND x.start_execution_date IS NOT NULL AND x.stop_execution_date IS NULL)")
        row=cursor.fetchone()
        return str(row[0]) if row else None
    finally:
        try:
            if locked:
                cursor.execute("EXEC sys.sp_releaseapplock @Resource=N'PortalMotivationCalculation',@LockOwner=N'Session';")
        finally:connection.close()


def validate(job):
    if not job.source_job_id or job.source_job.variant!='all_2026' or job.source_job.fact_year!=2026:
        raise ValidationError('Выберите исходное задание всех кварталов 2026.')
    from .shareholder_access import can_start
    if not job.owner_id or not can_start(job.owner):raise ValidationError('Администратор должен сохранить параметры основного задания.')


def save(form,user):
    """Install the existing full-year source before enabling the snapshot schedule."""
    if MainCalculationJob.objects.filter(pk=1,last_run__state__in=('queued','running')).exists():
        raise ValidationError('Основной расчёт уже выполняется или ожидает запуска. Дождитесь его завершения перед сохранением параметров.')
    job=form.save(commit=False)
    job.owner=user
    job.threshold_percent=0
    validate(job)
    from . import calculation_jobs
    calculation_jobs.sync_job(job.source_job)
    # Its Agent schedule is separate; this job reads its installed procedures.
    job.source_job.synced=True
    job.source_job.error=''
    job.source_job.save(update_fields=['synced','error'])
    with transaction.atomic():
        current,_=MainCalculationJob.objects.get_or_create(pk=1)
        current=MainCalculationJob.objects.select_for_update().get(pk=1)
        if current.last_run_id and current.last_run.state in ('queued','running'):
            raise ValidationError('Дождитесь завершения основного расчёта перед изменением параметров.')
        for field in ('source_job','owner','mode','enabled','run_at','scenario','threshold_percent','forecast_usd_rub'):
            setattr(current,field,getattr(job,field))
        current.save()
    return current


def start(user=None, trigger=None):
    from contextlib import ExitStack
    from base import portal_updates
    from scripts import portal_update_state as protocol
    # Hold the same lock as the updater until the queued run is committed.
    with ExitStack() as stack:
        try:
            stack.enter_context(protocol.lock(protocol.directory(portal_updates.root()) / 'dispatch.lock'))
            busy = portal_updates.update_in_progress()
        except OSError as error:
            if user is None:
                return None
            raise ValidationError('Не удалось проверить запуск обновления портала. Повторите позже.') from error
        if busy:
            if user is None:
                return None  # The scheduler will retry without consuming the trigger.
            raise ValidationError('Идёт обновление портала. Запустите расчёт после его завершения.')
        return _start(user, trigger)


def _start(user, trigger):
    with transaction.atomic():
        job=MainCalculationJob.objects.select_for_update().select_related('source_job','owner','last_run').get(pk=1)
        validate(job)
        if user is not None:
            from .shareholder_access import can_start
            if not can_start(user):raise ValidationError('Нет права запуска расчёта.')
        elif not job.enabled or job.mode=='manual':return None
        if trigger:
            if job.mode=='once' and (not job.run_at or job.run_at>timezone.now() or trigger!='once:'+job.run_at.isoformat()):return None
            if job.mode=='daily' and not trigger.startswith('prepared:'):return None
        if job.last_run_id and job.last_run.state in ('queued','running'):
            if trigger:return None
            raise ValidationError('Основной расчёт уже выполняется.')
        if trigger and job.last_trigger==trigger:return None
        cutoff=min(timezone.localdate(timezone=ZoneInfo('Europe/Moscow')),date(2026,12,31))
        if cutoff.year<2026:raise ValidationError('Факт 2026 ещё недоступен.')
        run=runner.create({'source_job':job.source_job,'name':'Основной расчёт 2026','as_of':cutoff,
            'scenario':job.scenario,'quarters':[1,2,3,4],'threshold_percent':job.threshold_percent,
            'forecast_usd_rub':job.forecast_usd_rub},user or job.owner)
        job.last_run=run
        if trigger:job.last_trigger=trigger
        job.save(update_fields=['last_run','last_trigger'])
        # Link history without relying on titles or matching dates.
        run.main_job=job
        run.save(update_fields=['main_job'])
        transaction.on_commit(lambda:runner.launch(run))
        return run


def tick(connector=None):
    job=MainCalculationJob.objects.select_related('source_job','owner','last_run').filter(pk=1).first()
    if job is None:return None
    from .main_worker import recover
    if recover(job.last_run):
        return None
    if not job.enabled or job.mode=='manual':return None
    if job.last_run_id and job.last_run.state in ('queued','running'):return None
    if job.mode=='once':
        if not job.run_at or job.run_at>timezone.now():return None
        trigger='once:'+job.run_at.isoformat()
        if job.last_trigger==trigger:return None
        if not prepared_token(connector):return None
    else:
        token=prepared_token(connector)
        if not token:return None
        trigger='prepared:'+token
    return start(trigger=trigger)
