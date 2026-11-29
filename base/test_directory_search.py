import json
import subprocess
from types import SimpleNamespace
from unittest.mock import patch
from django.core.cache import cache
from django.test import SimpleTestCase, override_settings
from .directory_search import search_accounts, _catalog_lock


@override_settings(AD_NETBIOS_DOMAIN='DAICHI')
class DirectorySearchTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.windows = patch('base.directory_search.os', SimpleNamespace(name='nt', environ={'PORTAL_AD_DIRECTORY_SERVER': 'dc.example.test'}))
        self.windows.start()
        self.addCleanup(self.windows.stop)
        self.addCleanup(cache.clear)

    def result(self):
        return SimpleNamespace(returncode=0, stdout=json.dumps([
            {'username': 'daichi\\semenov', 'full_name': 'Семёнов Иван'},
            {'username': 'daichi\\petrov', 'full_name': 'Петров Пётр'},
        ], ensure_ascii=False).encode('utf-8'))

    def test_catalog_cached_across_different_queries_and_dc_passed(self):
        with patch('base.directory_search.subprocess.run', return_value=self.result()) as run:
            self.assertEqual(search_accounts('Семенов')[0]['username'], 'daichi\\semenov')
            self.assertEqual(search_accounts('Петров')[0]['username'], 'daichi\\petrov')
            self.assertEqual(search_accounts('неизвестный'), [])
            self.assertEqual(run.call_count, 1)
            self.assertEqual(run.call_args.args[0][-3:-1], ['DAICHI', 'dc.example.test'])
            self.assertEqual(run.call_args.kwargs['timeout'], 120)

    def test_timeout_returns_actionable_message_and_releases_lock(self):
        with patch('base.directory_search.subprocess.run', side_effect=subprocess.TimeoutExpired('worker', 10)):
            with self.assertRaisesRegex(RuntimeError, '2 минуты'):
                search_accounts('Семенов')
        self.assertFalse(_catalog_lock.locked())
        with patch('base.directory_search.subprocess.run', return_value=self.result()):
            self.assertEqual(len(search_accounts('Семенов')), 1)

    def test_parallel_refresh_does_not_start_second_worker(self):
        _catalog_lock.acquire()
        try:
            with patch('base.directory_search.subprocess.run') as run:
                with self.assertRaisesRegex(RuntimeError, 'уже загружается'):
                    search_accounts('Семенов')
                run.assert_not_called()
        finally:
            _catalog_lock.release()

    def test_failed_worker_is_not_cached(self):
        with patch('base.directory_search.subprocess.run', return_value=SimpleNamespace(returncode=1)):
            with self.assertRaisesRegex(RuntimeError, 'DOMAIN'):
                search_accounts('Семенов')
        with patch('base.directory_search.subprocess.run', return_value=self.result()) as run:
            self.assertTrue(search_accounts('Семенов'))
            run.assert_called_once()

    def test_latin_login_uses_targeted_lookup_and_cache_is_per_account(self):
        with patch('base.directory_search.subprocess.run', return_value=self.result()) as run:
            self.assertEqual(search_accounts('semenov')[0]['username'], 'daichi\\semenov')
            self.assertEqual(run.call_args.args[0][-1], 'semenov')
            search_accounts('DAICHI\\semenov')
            self.assertEqual(run.call_count, 1)
            search_accounts('petrov')
            self.assertEqual(run.call_count, 2)
            self.assertEqual(run.call_args.args[0][-1], 'petrov')

    @override_settings(AD_UPN_SUFFIX='example.test')
    def test_native_dc_discovery_preserved_when_no_controller_override(self):
        with patch('base.directory_search.os', SimpleNamespace(name='nt', environ={})):
            with patch('base.directory_search.subprocess.run', return_value=self.result()) as run:
                search_accounts('semenov')
                self.assertEqual(run.call_args.args[0][-2], '')

    def test_native_exact_lookup_skips_controller_discovery_and_enumeration(self):
        from .directory_search import _read_windows_accounts
        expected = [{'username': 'tt\\akrasnoperov', 'full_name': 'Красноперов Иван'}]
        with patch('base.directory_search.lookup_account', return_value=expected) as lookup, patch('base.directory_search.ctypes.WinDLL', create=True) as netapi:
            self.assertEqual(_read_windows_accounts('TT', '', 'akrasnoperov'), expected)
            lookup.assert_called_once_with('TT', 'akrasnoperov')
            netapi.assert_not_called()

    def test_background_load_is_shared_and_returns_result_after_polling(self):
        from concurrent.futures import Future
        from .directory_search import DirectoryPending, _jobs
        job = Future()
        _jobs.clear()
        self.addCleanup(_jobs.clear)
        with patch('base.directory_search._workers.submit', return_value=job) as submit:
            for query in ('Семенов', 'Петров'):
                with self.assertRaises(DirectoryPending):
                    search_accounts(query, background=True)
            submit.assert_called_once()
            self.assertFalse(job.cancelled())
            job.set_result(json.loads(self.result().stdout))
            self.assertEqual(search_accounts('Семенов', background=True)[0]['username'], 'daichi\\semenov')
            self.assertEqual(search_accounts('Петров', background=True)[0]['username'], 'daichi\\petrov')
            submit.assert_called_once()

    def test_background_failure_reported_instead_of_empty_results(self):
        from concurrent.futures import Future
        from .directory_search import DirectoryPending, _jobs
        job = Future()
        _jobs.clear()
        self.addCleanup(_jobs.clear)
        with patch('base.directory_search._workers.submit', return_value=job):
            with self.assertRaises(DirectoryPending):
                search_accounts('Бурукин', background=True)
            job.set_exception(RuntimeError('Контроллер недоступен'))
            with self.assertRaisesRegex(RuntimeError, 'Контроллер недоступен'):
                search_accounts('Бурукин', background=True)

    def test_selected_and_qualified_domain_searches_do_not_mix_accounts(self):
        domains = {'daichi': 'daichi.local', 'tt': 'tt.daichi.local'}
        result = SimpleNamespace(returncode=0, stdout=json.dumps([{'username': 'tt\\krasnoperov', 'full_name': 'Красноперов Иван'}]).encode('utf-8'))
        with patch('base.windows_domains.domain_map', return_value=domains), patch('base.directory_search.subprocess.run', return_value=result) as run:
            self.assertEqual(search_accounts('TT\\krasnoperov')[0]['username'], 'tt\\krasnoperov')
            self.assertEqual(run.call_args.args[0][-3:], ['TT', '', 'krasnoperov'])
            self.assertEqual(search_accounts('krasnoperov', domain='TT')[0]['username'], 'tt\\krasnoperov')
            self.assertEqual(run.call_count, 1)
            with self.assertRaisesRegex(RuntimeError, 'Домен не найден'):
                search_accounts('EXTERNAL\\krasnoperov')

    def test_native_worker_error_preserves_stage_and_windows_code(self):
        from .directory_search import _load_catalog
        from .windows_directory import WindowsDirectoryError
        response = SimpleNamespace(returncode=1, stdout=b'{"error":{"stage":"NetGetDCName","code":1355}}')
        with patch('base.directory_search.subprocess.run', return_value=response):
            with self.assertRaisesRegex(WindowsDirectoryError, 'NetGetDCName: ошибка Windows 1355'):
                _load_catalog('TT', '', '', 'sid-error-test')

    def test_selected_domain_controller_does_not_depend_on_primary_domain(self):
        env={'PORTAL_AD_DIRECTORY_SERVERS':'SPB=dc-spb.example.test;TT=dc-tt.example.test',
             'PORTAL_AD_DIRECTORY_SERVER':'dc-primary.example.test'}
        with patch('base.directory_search.os',SimpleNamespace(name='nt',environ=env)), patch('base.windows_domains.domain_map',return_value={'daichi':'example.test','spb':'spb.example.test','tt':'tt.example.test'}), patch('base.directory_search.subprocess.run',return_value=self.result()) as run:
            search_accounts('Семенов',domain='SPB')
            self.assertEqual(run.call_args.args[0][-3:-1],['SPB','dc-spb.example.test'])
            search_accounts('Семенов',domain='TT')
            self.assertEqual(run.call_args.args[0][-2],'dc-tt.example.test')
            search_accounts('Семенов',domain='DAICHI')
            self.assertEqual(run.call_args.args[0][-2],'dc-primary.example.test')
            env['PORTAL_AD_DIRECTORY_SERVERS']='SPB=dc-new.example.test'
            search_accounts('Семенов',domain='SPB')
            self.assertEqual(run.call_args.args[0][-2],'dc-new.example.test')
            self.assertEqual(run.call_count,4)

    def test_mapping_is_case_insensitive_and_unknown_domains_remain_blocked(self):
        from .directory_search import directory_server
        with patch('base.directory_search.os',SimpleNamespace(name='nt',environ={'PORTAL_AD_DIRECTORY_SERVERS':' spb = dc-spb.example.test '})):
            self.assertEqual(directory_server('SPB'),'dc-spb.example.test')
            self.assertEqual(directory_server('TT'),'')
            with patch('base.windows_domains.domain_map',return_value={'daichi':'example.test'}):
                with self.assertRaisesRegex(RuntimeError,'Домен не найден'):search_accounts('Семенов',domain='SPB')

    def test_invalid_controller_map_is_reported(self):
        from .directory_search import directory_server
        for value in ['SPB','SPB=','SPB=one;spb=two']:
            with patch('base.directory_search.os',SimpleNamespace(name='nt',environ={'PORTAL_AD_DIRECTORY_SERVERS':value})):
                with self.assertRaisesRegex(RuntimeError,'PORTAL_AD_DIRECTORY_SERVERS'):directory_server('SPB')
