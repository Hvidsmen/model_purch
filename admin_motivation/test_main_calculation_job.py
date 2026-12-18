from datetime import timedelta
from unittest.mock import patch,Mock
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from django.core.exceptions import ValidationError
from django.contrib.auth.models import User
from base.testing import authorize_admin
from .models import MainCalculationJob,MotivationCalculationSchedule,ShareholderCalculation
from .services import main_calculation_job as service
from .main_job_forms import MainJobForm


class MainJobTests(TestCase):
    def test_failed_main_diagnostic_is_scoped_and_redacted(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        run = service.start(self.user)
        url = reverse('motivation_main_job_monitor')
        params = {'diagnostic': str(run.pk)}
        self.assertEqual(self.client.get(url, params).status_code, 404)
        run.state = 'failed'
        run.error = 'Код: abcdef012345'
        run.save()
        self.assertTrue(self.client.get(url).json()['history'][0]['diagnostic'])
        with TemporaryDirectory() as root, self.settings(BASE_DIR=root):
            directory = Path(root) / '.local' / 'shareholder-runs'
            directory.mkdir(parents=True)
            path = directory / f'{run.pk}.log'
            marker = f'Shareholder calculation {run.pk} failed, reference '
            trace = ('\n  File "C:/secret/admin_motivation/services/shareholder_runner.py", line 98\n'
                     "django.db.utils.ProgrammingError: ('42S22', '[42S22] secret (207) (SQLExecDirectW)')")
            path.write_text(marker + '123456abcdef' + trace)
            self.assertNotContains(self.client.get(url, params), '42S22')
            path.write_text(marker + 'abcdef012345' + trace)
            response = self.client.get(url, params)
            self.assertContains(response, 'shareholder_runner.py:98')
            self.assertContains(response, 'SQLSTATE 42S22, SQL 207')
            self.assertNotContains(response, 'secret')
            with patch('admin_motivation.operation_views.can_access', return_value=False), patch(
                    'admin_motivation.operation_views.role_for', return_value='financier'):
                self.assertEqual(self.client.get(url, params).status_code, 403)
            run.main_job = None
            run.save()
            self.assertEqual(self.client.get(url, params).status_code, 404)

    def test_cleanup_does_not_mask_original_sql_failure(self):
        run = service.start(self.user)
        conn, cursor = Mock(), Mock()
        cursor.fetchone.return_value = (0,)
        cursor.execute.side_effect = [None, RuntimeError("('08S01', 'secret')"), RuntimeError('release')]
        conn.close.side_effect = RuntimeError('close')
        with self.assertLogs(service.runner.logger, level='WARNING'):
            service.runner.run_calculation(run.pk, connector=lambda *args: (conn, cursor))
        run.refresh_from_db()
        self.assertEqual(run.state, 'failed')
        self.assertIn('Подключение', run.stage)
        self.assertIn('08S01', run.error)
        self.assertNotIn('secret', run.error)
        conn.close.assert_called_once()

    def setUp(self):
        self.user=authorize_admin(self.client)
        self.moscow=MotivationCalculationSchedule.objects.create(name='Д-Москва 2026',variant='main',fact_year=2026,plan_version='Moscow')
        self.source=MotivationCalculationSchedule.objects.create(name='Full source',variant='all_2026',fact_year=2026,plan_version='Full plan',synced=True)
        self.job,_=MainCalculationJob.objects.update_or_create(pk=1,defaults={'source_job':self.source,'owner':self.user})

    def terminal(self,run):
        ShareholderCalculation.objects.filter(pk=run.pk).update(state='completed',stage='Готово')

    def stale_run(self):
        from .services.main_worker import identity
        import os
        run = service.start(self.user)
        run.state = 'running'
        run.stage = 'Прогноз · Политики · сохранено строк: 421 000'
        run.started_at = timezone.now() - timedelta(hours=23)
        run.metadata = dict(identity(os.getpid()), progress_at=int(run.started_at.timestamp()))
        run.save()
        return run

    def test_scheduler_releases_only_confirmed_missing_worker(self):
        from .services import main_worker
        run = self.stale_run()
        self.assertTrue(main_worker.worker_alive(run))
        for alive in (True, None):
            with patch.object(main_worker, '_alive', return_value=alive):
                service.tick()
                run.refresh_from_db()
                self.assertEqual(run.state, 'running')
        with patch.object(main_worker, '_alive', return_value=False):
            service.tick()
        run.refresh_from_db()
        self.assertEqual(run.state, 'failed')
        self.assertIn('421 000', run.stage)
        self.assertIsNotNone(run.completed_at)
        self.assertNotEqual(service.start(self.user).pk, run.pk)

    def test_stale_recovery_never_overwrites_new_progress_or_completion(self):
        from .services import main_worker
        run = self.stale_run()
        with patch.object(main_worker, '_alive', return_value=False):
            service.runner.progress(run, run.stage)
            self.assertFalse(main_worker.recover(run))
            self.terminal(run)
            self.assertFalse(main_worker.recover(run))
        run.refresh_from_db()
        self.assertEqual(run.state, 'completed')

    def test_legacy_recovery_requires_post_and_matching_run(self):
        from .services import main_worker
        run = self.stale_run()
        run.metadata = {}
        run.save()
        url = reverse('motivation_main_calculations')
        with patch.object(main_worker, '_legacy_alive', return_value=False) as check:
            service.tick()
            data = self.client.get(reverse('motivation_main_job_monitor')).json()
            self.assertEqual(data['recover_id'], str(run.pk))
            self.client.post(url, {'action':'recover_main_job', 'run_id':'other'})
            check.assert_not_called()
            self.client.post(url, {'action':'recover_main_job', 'run_id':str(run.pk)})
            check.assert_called_once()
        run.refresh_from_db()
        self.assertEqual(run.state, 'failed')

    def test_da_and_sb_updates_cannot_interrupt_a_calculation(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from base import portal_updates
        from scripts import portal_update_state as protocol
        with TemporaryDirectory() as folder, self.settings(BASE_DIR=Path(folder)), patch.object(
                portal_updates, 'windows_supported', return_value=True), patch.object(
                portal_updates.subprocess, 'run') as command:
            protocol.write(Path(folder) / '.local' / 'browser-updates.json',
                           dict(root=folder, task_name='update', portal_task_name='portal'))
            for sb_only in (False, True):
                update, _, _ = portal_updates.create(self.user, sb_only=sb_only)
                run = service.start(self.user)
                with self.assertRaisesMessage(ValueError, 'основной расчёт'):
                    portal_updates.launch(update['id'])
                self.assertEqual(protocol.active(folder)['status'], 'failed')
                run.state = 'running'
                run.save()
                with self.assertRaisesMessage(ValueError, 'основной расчёт'):
                    portal_updates.create(self.user, sb_only=sb_only)
                self.terminal(run)
            command.assert_not_called()

    def test_update_defers_daily_run_without_losing_trigger(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from scripts import portal_update_state as protocol
        self.job.mode = 'daily'
        self.job.enabled = True
        self.job.save()
        with TemporaryDirectory() as folder, self.settings(BASE_DIR=Path(folder)), patch.object(
                service, 'prepared_token', return_value='daily-1'):
            protocol.write(Path(folder) / '.local' / 'browser-updates.json',
                           dict(root=folder, task_name='update', portal_task_name='portal'))
            update, _, _ = protocol.create(folder, self.user.pk, 'Admin')
            protocol.write(protocol.run_directory(folder, update['id']) / 'request.json', {'armed':True})
            self.assertIsNone(service.tick())
            protocol.update(folder, update['id'], status='running')
            self.assertIsNone(service.tick())
            with self.assertRaisesMessage(ValidationError, 'обновление портала'):
                service.start(self.user)
            self.job.refresh_from_db()
            self.assertFalse(self.job.last_trigger)
            protocol.update(folder, update['id'], status='completed')
            run = service.tick()
            self.assertIsNotNone(run)
            self.terminal(run)
            self.assertIsNone(service.tick())

    def test_interrupted_run_correlates_only_nearby_stop_without_actor_data(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from scripts import portal_update_state as protocol
        from .services.calculation_failure import diagnostic
        run = self.stale_run()
        run.stage = 'Расчёт прерван · ' + run.stage
        run.metadata['progress_at'] = 1800000000
        with TemporaryDirectory() as folder, self.settings(BASE_DIR=Path(folder)):
            path = protocol.run_directory(folder, 'a'*32) / 'status.json'
            moment = timezone.datetime.fromtimestamp(1800000008, tz=timezone.get_current_timezone())
            protocol.write(path, dict(started_at='test', actor='private', events=[
                dict(stage='stop', at=moment.isoformat())]))
            self.assertIn('Через 8 с', diagnostic(run))
            self.assertNotIn('private', diagnostic(run))
            run.metadata['progress_at'] -= 3600
            self.assertNotIn('запросило остановку', diagnostic(run))

    def test_center_shows_both_independent_jobs_and_settings(self):
        page=self.client.get(reverse('motivation_main_calculations'))
        self.assertContains(page,'Основной расчёт · 2026')
        self.assertContains(page,'Д-Москва 2026')
        self.assertContains(page,'save_main_job')
        self.assertContains(page,'run_main_job')
        self.assertContains(page,reverse('motivation_main_job_monitor'))
        self.assertEqual(self.client.get(reverse('motivation_main_calculations'),{'year':'2027'}).status_code,200)

    def test_progress_age_is_distinct_from_runtime_and_polling(self):
        run = service.start(self.user)
        url = reverse('motivation_main_job_monitor')
        now = timezone.now()
        self.assertIsNone(self.client.get(url).json()['progress_age_seconds'])
        run.state = 'running'
        run.started_at = now - timedelta(minutes=20)
        run.metadata = {'source': 'test'}
        run.save()
        with patch.object(timezone, 'now', return_value=now):
            service.runner.progress(run, 'Партнёры · Директора')
        with patch.object(timezone, 'now', return_value=now + timedelta(minutes=6)):
            data = self.client.get(url).json()
            self.assertEqual(data['progress_age_seconds'], 360)
            self.assertEqual(data['elapsed_seconds'], 1560)
            self.assertEqual(data['state'], 'running')
        run.refresh_from_db()
        self.assertEqual(run.metadata['source'], 'test')
        self.terminal(run)
        self.assertIsNone(self.client.get(url).json()['progress_age_seconds'])

    def test_main_progress_identifies_job_independently_of_branch_merging(self):
        run = service.start(self.user)
        run.state = 'running'
        run.save(update_fields=['state'])
        cursor = Mock(description=[('АвторСделки',)])
        cursor.fetchmany.side_effect = [[('Тест',)], []]
        service.runner.save_query(run, cursor, 'combined', 'partners_pol', 'SELECT fixture')
        status = self.client.get(reverse('motivation_main_job_monitor')).json()
        self.assertIn('Основной расчёт 2026 · Партнёры · Политики', status['stage'])
        self.assertIn('сохранено строк: 1', status['stage'])
        self.assertNotIn('Москва', status['stage'])
        self.assertEqual(status['history'][0]['stage'], status['stage'])
        run.scenario = 'separate'
        self.assertIn('вариант 1 из 2', service.runner.scenario_label(run, 'combined'))
        self.assertIn('вариант 2 из 2', service.runner.scenario_label(run, 'separate'))
        run.main_job_id = None
        self.assertEqual(service.runner.scenario_label(run, 'combined'), 'Москва + ТТ')

    def test_manual_launch_freezes_full_year_and_links_only_own_history(self):
        with patch.object(service.runner,'launch') as launch,self.captureOnCommitCallbacks(execute=True):
            run=service.start(self.user)
        launch.assert_called_once_with(run)
        self.assertEqual(run.source_job_id,self.source.pk)
        self.assertEqual(run.main_job_id,1)
        self.assertEqual(run.quarters,[1,2,3,4])
        self.assertEqual(run.configuration['plan_version'],'Full plan')
        self.assertEqual(run.as_of.year,2026)
        self.moscow.refresh_from_db()
        self.assertEqual(self.moscow.plan_version,'Moscow')
        status=self.client.get(reverse('motivation_main_job_monitor')).json()
        self.assertEqual(status['state'],'queued')
        self.assertEqual(len(status['history']),1)
        with self.assertRaises(ValidationError):service.start(self.user)

    def test_daily_trigger_once_per_prepared_set_and_manual_retry(self):
        self.job.mode='daily';self.job.enabled=True;self.job.save()
        with patch.object(service,'prepared_token',return_value='set-1'),patch.object(service.runner,'launch'),self.captureOnCommitCallbacks(execute=True):
            run=service.tick()
            self.assertIsNotNone(run)
            self.assertIsNone(service.tick())
            self.terminal(run)
            self.assertIsNone(service.tick())
            retry=service.start(self.user)
            self.assertNotEqual(run.pk,retry.pk)
            self.terminal(retry)
        with patch.object(service,'prepared_token',return_value='set-2'),patch.object(service.runner,'launch'):
            self.assertIsNotNone(service.tick())

    def test_disabled_manual_or_busy_preparation_does_not_start(self):
        with patch.object(service,'prepared_token') as token:
            self.assertIsNone(service.tick());token.assert_not_called()
        self.job.enabled=True;self.job.mode='daily';self.job.save()
        with patch.object(service,'prepared_token',return_value=None):self.assertIsNone(service.tick())
        self.assertFalse(ShareholderCalculation.objects.filter(main_job=self.job).exists())

    def test_once_waits_and_does_not_repeat(self):
        self.job.mode='once';self.job.enabled=True;self.job.run_at=timezone.now()+timedelta(days=1);self.job.save()
        with patch.object(service,'prepared_token') as token:self.assertIsNone(service.tick());token.assert_not_called()
        self.job.run_at=timezone.now()-timedelta(seconds=5);self.job.save()
        with patch.object(service,'prepared_token',return_value='set'),patch.object(service.runner,'launch'):
            run=service.tick();self.assertIsNotNone(run);self.terminal(run)
            self.assertIsNone(service.tick())

    def test_save_while_active_is_rejected_before_touching_sql_or_saved_settings(self):
        with patch.object(service.runner,'launch'):
            run=service.start(self.user)
        for state in ('queued','running'):
            ShareholderCalculation.objects.filter(pk=run.pk).update(state=state)
            self.job.refresh_from_db()
            form=MainJobForm({'source_job':self.source.pk,'scenario':'combined','mode':'daily','enabled':'on'},instance=self.job)
            self.assertTrue(form.is_valid(),form.errors)
            with patch('admin_motivation.services.calculation_jobs.sync_job') as sync:
                with self.assertRaisesMessage(ValidationError,'Дождитесь его завершения'):
                    service.save(form,self.user)
                sync.assert_not_called()
            self.job.refresh_from_db()
            self.assertEqual(self.job.mode,'manual')
            run.refresh_from_db();self.assertEqual(run.state,state)

    def test_save_installs_source_and_never_uses_moscow_procedure(self):
        data={'source_job':self.source.pk,'scenario':'combined','threshold_percent':'1','mode':'daily','enabled':'on'}
        form=MainJobForm(data,instance=self.job);self.assertTrue(form.is_valid(),form.errors)
        with patch('admin_motivation.services.calculation_jobs.sync_job') as sync:
            service.save(form,self.user)
        self.assertEqual(sync.call_args.args[0].variant,'all_2026')
        self.assertFalse(MainJobForm({**data,'source_job':self.moscow.pk},instance=self.job).is_valid())
        self.assertNotIn('threshold_percent',MainJobForm(instance=self.job).fields)

    def test_no_settings_write_or_launch_for_non_admin(self):
        self.client.force_login(User.objects.create_user(username='ordinary'))
        for path in ('motivation_main_calculations','motivation_main_job_monitor'):
            self.assertEqual(self.client.get(reverse(path)).status_code,403)
        with self.assertRaises(ValidationError):service.start(User.objects.get(username='ordinary'))

    def test_missing_seed_after_old_fixture_keeps_page_readable(self):
        MainCalculationJob.objects.all().delete()
        self.assertEqual(self.client.get(reverse('motivation_main_calculations')).status_code,200)
        self.assertEqual(self.client.get(reverse('motivation_main_job_monitor')).status_code,200)
        self.assertIsNone(service.tick())

    def test_prepared_probe_closes_connection_on_busy_or_failure(self):
        conn,cur=Mock(),Mock();cur.fetchone.return_value=(-1,)
        self.assertIsNone(service.prepared_token(lambda *args:(conn,cur)));conn.close.assert_called_once()
        conn.reset_mock();cur.execute.side_effect=RuntimeError('offline')
        with self.assertRaises(RuntimeError):service.prepared_token(lambda *args:(conn,cur))
        conn.close.assert_called_once()

    def test_prepared_probe_releases_session_lock_before_pooled_close(self):
        conn, cur = Mock(), Mock()
        events = []
        cur.execute.side_effect = lambda sql: events.append('release' if 'sp_releaseapplock' in sql else 'query')
        conn.close.side_effect = lambda: events.append('close')
        for token in ('ready-set', None):
            events.clear()
            cur.fetchone.side_effect = [(0,), (token,) if token else None]
            self.assertEqual(service.prepared_token(lambda *args: (conn, cur)), token)
            self.assertEqual(events[-2:], ['release', 'close'])
        events.clear()
        cur.fetchone.side_effect = [(0,)]
        def fail_read(sql):
            if 'PortalPreparedSalesActive' in sql:raise RuntimeError('read failed')
            events.append('release' if 'sp_releaseapplock' in sql else 'query')
        cur.execute.side_effect = fail_read
        with self.assertRaises(RuntimeError):service.prepared_token(lambda *args: (conn, cur))
        self.assertEqual(events[-2:], ['release', 'close'])

    def test_post_settings_and_run_use_main_endpoint_not_moscow(self):
        url=reverse('motivation_main_calculations')
        with patch('admin_motivation.services.calculation_jobs.sync_job'):
            response=self.client.post(url,{'action':'save_main_job','source_job':self.source.pk,
                'scenario':'combined','threshold_percent':'2','mode':'manual'})
        self.assertEqual(response.status_code,302)
        with patch.object(service.runner,'launch'),self.captureOnCommitCallbacks(execute=True):
            response=self.client.post(url,{'action':'run_main_job'})
        self.assertEqual(response.status_code,302)
        self.job.refresh_from_db()
        self.assertEqual(self.job.last_run.threshold_percent,0)
        self.assertEqual(self.job.last_run.source_job_id,self.source.pk)
        self.moscow.refresh_from_db();self.assertEqual(self.moscow.plan_version,'Moscow')

    def test_old_slices_remain_separate_from_job_history(self):
        ShareholderCalculation.objects.create(name='Previous manual',as_of=timezone.localdate().replace(year=2026),
            scenario='combined',quarters=[1,2,3,4],source_job=self.source,created_by=self.user,state='completed')
        status=self.client.get(reverse('motivation_main_job_monitor')).json()
        self.assertEqual(status['history'],[])
