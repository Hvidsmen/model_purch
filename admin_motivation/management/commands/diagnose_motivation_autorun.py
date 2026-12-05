"""Read-only diagnostics of both independent motivation scheduling layers."""
import json
from django.core.management.base import BaseCommand
from django.utils import timezone
from admin_motivation.models import MainCalculationJob
from admin_motivation.conns import connect_database

QUERIES = {
    'server_clock': 'SELECT CONVERT(varchar(40),SYSDATETIMEOFFSET(),127) AS server_time,SYSUTCDATETIME() AS utc_time',
    'calculation_locks': """SELECT l.request_session_id,l.request_mode,l.request_status,l.resource_description,
 s.status AS session_status,s.host_name,s.program_name,s.login_name,s.last_request_start_time,s.last_request_end_time
 FROM sys.dm_tran_locks l LEFT JOIN sys.dm_exec_sessions s ON s.session_id=l.request_session_id
 WHERE l.resource_type='APPLICATION' AND l.resource_database_id=DB_ID()
 AND l.resource_description LIKE N'%PortalMotivationCalculation%'""",
    'agent_service': "SELECT servicename,status_desc,last_startup_time FROM sys.dm_server_services WHERE servicename LIKE N'SQL Server Agent%'",
    'preparation_clock': "SELECT MoscowTime,Enabled FROM motivation.PortalPreparationSchedule WHERE Id=1",
    'jobs_and_clocks': """SELECT j.name,j.enabled AS job_enabled,s.name AS schedule_name,
 s.enabled AS schedule_enabled,s.freq_type,s.freq_interval,s.active_start_date,s.active_end_date,
 s.active_start_time,js.next_run_date,js.next_run_time
 FROM msdb.dbo.sysjobs j LEFT JOIN msdb.dbo.sysjobschedules js ON js.job_id=j.job_id
 LEFT JOIN msdb.dbo.sysschedules s ON s.schedule_id=js.schedule_id
 WHERE j.name IN(N'PortalMotivation_PrepareSales',N'PortalMotivation_PrepareSales_Daily')""",
    'agent_activity': """SELECT j.name,a.start_execution_date,a.stop_execution_date
 FROM msdb.dbo.sysjobactivity a JOIN msdb.dbo.sysjobs j ON j.job_id=a.job_id
 WHERE a.session_id=(SELECT MAX(session_id) FROM msdb.dbo.syssessions)
 AND j.name IN(N'PortalMotivation_PrepareSales',N'PortalMotivation_PrepareSales_Daily')""",
    'agent_history': """SELECT TOP(12) j.name,h.step_id,h.run_status,h.run_date,h.run_time,h.sql_message_id,h.message
 FROM msdb.dbo.sysjobhistory h JOIN msdb.dbo.sysjobs j ON j.job_id=h.job_id
 WHERE j.name IN(N'PortalMotivation_PrepareSales',N'PortalMotivation_PrepareSales_Daily')
 ORDER BY h.instance_id DESC""",
    'preparation_history': """SELECT TOP(5) RunId,StartedAt,CompletedAt,State_,Stage_,ErrorNumber_
 FROM motivation.PortalPreparedSalesRun ORDER BY StartedAt DESC""",
}


class Command(BaseCommand):
    help = 'Read preparation Agent schedules and main calculation settings; does not start or change jobs.'

    def handle(self, *args, **options):
        result = {'checked_at_utc': timezone.now().isoformat(), 'read_only': True}
        job = MainCalculationJob.objects.select_related('last_run').filter(pk=1).first()
        result['main_job'] = None if job is None else {
            'enabled': job.enabled, 'mode': job.mode, 'run_at': job.run_at,
            'source_job_id': job.source_job_id, 'last_trigger': job.last_trigger,
            'last_run_id': job.last_run_id, 'last_run_state': job.last_run.state if job.last_run_id else None,
        }
        connection = None
        try:
            connection, cursor = connect_database('vm-dwh', 'DataWH')
            connection.timeout = 15
            for name, sql in QUERIES.items():
                try:
                    cursor.execute(sql)
                    fields = [column[0] for column in cursor.description]
                    result[name] = [dict(zip(fields, row)) for row in cursor.fetchall()]
                except Exception as exc:
                    # Do not print connection strings or driver exception messages.
                    result[name] = {'unavailable': type(exc).__name__}
        except Exception as exc:
            result['dwh_connection'] = {'unavailable': type(exc).__name__}
        finally:
            if connection is not None:
                connection.rollback()
                connection.close()
        self.stdout.write(json.dumps(result, ensure_ascii=False, indent=2, default=str))
