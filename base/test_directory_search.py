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

    def test_domain_catalog_partial_name_and_empty_directory(self):
        cache.set('portal-domain-users:daichi:dc.example.test',
                  [{'username': r'daichi\abolshov', 'full_name': ''}])
        self.assertEqual(search_accounts('Бол', domain='DAICHI', background=True)[0]['match'], 'latin')
        cache.set('portal-domain-users:daichi:dc.example.test', [])
        cache.set('portal-display-users:daichi:dc.example.test', [])
        with patch('base.directory_search._background_catalog', return_value=[]), self.assertRaisesRegex(RuntimeError, 'не вернула активных'):
            search_accounts('Бол', domain='DAICHI', background=True)

    def test_interactive_surname_prefix_and_qualified_login(self):
        row = {'username': r'daichi\askorobogatko', 'full_name': ''}
        key = 'portal-domain-users:daichi:dc.example.test'
        cache.set(key, [row])
        cache.set(key + ':login:skoro', [])
        self.assertEqual(search_accounts('Скоро', background=True), [dict(row, match='latin')])
        self.assertEqual(search_accounts('Skoro', background=True), [row])
        self.assertEqual(search_accounts(r'DAICHI\Skoro', background=True), [])
        self.assertEqual(search_accounts('Skoro'), [])

    def test_partial_name_uses_second_windows_list_when_login_missing_from_catalog(self):
        from .directory_search import DirectoryPending, _jobs
        from concurrent.futures import Future
        row = {'username': r'daichi\askorobagatko', 'full_name': 'Скоробагатько Алёна'}
        key = 'portal-domain-users:daichi:dc.example.test'
        cache.set(key, [{'username': r'daichi\auser', 'full_name': 'Другой'}])
        cache.set(key + ':login:askorobagatko', [row])
        self.assertEqual(search_accounts(r'DAICHI\ASkorobagatko', background=True), [row])
        job = Future()
        self.addCleanup(_jobs.clear)
        with patch('base.directory_search._workers.submit', return_value=job) as submit:
            with self.assertRaises(DirectoryPending):
                search_accounts('скоро', background=True)
            fn, *args = submit.call_args.args
            response = SimpleNamespace(returncode=0, stdout=json.dumps([row]).encode())
            with patch('base.directory_search.subprocess.run', return_value=response) as run:
                job.set_result(fn(*args))
                self.assertEqual(run.call_args.args[0][-5:], ['DAICHI', 'dc.example.test', '', '', 'display'])
            self.assertEqual(search_accounts('скоро', background=True), [row])
            submit.assert_called_once()

    def test_surname_fallback_after_both_windows_lists_miss(self):
        from concurrent.futures import Future
        from .directory_search import DirectoryPending, _jobs
        self.addCleanup(_jobs.clear)
        row = {'username': r'daichi\trumyantsev', 'full_name': 'Румянцев Тест'}
        other = dict(row, username=r'tt\trumyantsev')
        for source in ('domain', 'display'):
            cache.set(f'portal-{source}-users:daichi:dc.example.test',
                      [{'username': r'daichi\other', 'full_name': 'Другой'}])
        job = Future()
        with patch('base.directory_search._workers.submit', return_value=job) as submit:
            with self.assertRaises(DirectoryPending):
                search_accounts('Румянцев', background=True)
            fn, *args = submit.call_args.args
            result = SimpleNamespace(stdout=json.dumps([row, other]).encode())
            with patch('base.directory_surname.subprocess.run', return_value=result) as run:
                job.set_result(fn(*args))
                request = json.loads(run.call_args.kwargs['input'].decode('ascii'))
                self.assertEqual(request['domain'], 'DAICHI')
                self.assertEqual(request['server'], 'dc.example.test')
                self.assertIn('(sAMAccountName=*rumyantsev*)', request['filter'])
                self.assertNotIn('Румянцев', str(run.call_args.args))
            self.assertEqual(search_accounts('РУМЯНЦЕВ', background=True), [row])
            submit.assert_called_once()

    def test_fragment_search_checks_display_name_and_partial_login(self):
        from .directory_surname import _name_filter
        query = _name_filter('Толма')
        for part in ('(sn=*толма*)', '(displayName=*толма*)', '(cn=*толма*)', '(sAMAccountName=*tolma*)'):
            self.assertIn(part, query)
        self.assertEqual(_name_filter('Толма*)(cn=*'), '')
        self.assertNotIn('(sAMAccountName=**)', _name_filter('ььь'))

    def test_surname_error_is_not_an_empty_result(self):
        from .directory_surname import surname_accounts
        with patch('base.directory_surname.subprocess.run', side_effect=subprocess.TimeoutExpired('AD', 12)) as run:
            self.assertEqual(surname_accounts('DAICHI', '', 'Рум*'), [])
            run.assert_not_called()
            with self.assertRaisesRegex(RuntimeError, 'проверить ФИО'):
                surname_accounts('DAICHI', '', 'Румянцев')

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

    def test_selected_domain_name_search_passes_trusted_dns_to_worker(self):
        with patch('base.windows_domains.domain_map', return_value={'branch': 'branch.example.test'}), \
                patch('base.directory_search.subprocess.run', return_value=self.result()) as run:
            search_accounts('Надежда', domain='BRANCH')
            self.assertEqual(run.call_args.args[0][-4:], ['BRANCH', '', '', 'branch.example.test'])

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


class ControllerRetryTests(SimpleTestCase):
    def setUp(self):
        import ctypes
        from unittest.mock import MagicMock
        self.api = MagicMock()
        self.primary = ctypes.create_unicode_buffer(r'\\PDC')

        def primary(_, domain, out):
            out._obj.value = ctypes.addressof(self.primary)
            return 0

        def rediscover(_, domain, guid, site, flags, out):
            self.assertEqual(domain, 'branch.example.test')
            self.assertEqual(flags, 0x40020011)
            self.info = out._obj._type_(r'\\dc2.branch.example.test')
            ctypes.cast(out, ctypes.POINTER(type(out._obj)))[0] = ctypes.pointer(self.info)
            return 0

        self.api.NetGetDCName.side_effect = primary
        self.api.DsGetDcNameW.side_effect = rediscover
        dll = patch('base.directory_search.ctypes.WinDLL', return_value=self.api, create=True)
        dll.start()
        self.addCleanup(dll.stop)

    def test_display_pages_follow_windows_index_and_skip_disabled_accounts(self):
        import ctypes
        from ctypes import wintypes
        from .directory_search import _read_windows_accounts

        class Row(ctypes.Structure):
            _fields_ = [('name', wintypes.LPWSTR), ('comment', wintypes.LPWSTR),
                        ('flags', wintypes.DWORD), ('full_name', wintypes.LPWSTR),
                        ('user_id', wintypes.DWORD), ('next_index', wintypes.DWORD)]

        pages = {0: Row('disabled', '', 0x202, 'Отключён', 1, 7),
                 7: Row('machine$', '', 0x1000, '', 2, 20),
                 20: Row('ASkorobagatko', '', 0x200, 'Скоробагатько Алёна', 3, 0)}

        def read(server, level, index, limit, size, count, buffer):
            self.assertEqual((server, level), (r'\\PDC', 1))
            count._obj.value = 1
            buffer._obj.value = ctypes.addressof(pages[index])
            return 234 if index != 20 else 0

        self.api.NetQueryDisplayInformation.side_effect = read
        self.assertEqual(_read_windows_accounts('DAICHI', 'PDC', source='display'),
                         [{'username': r'daichi\askorobagatko', 'full_name': 'Скоробагатько Алёна'}])
        self.assertEqual(self.api.NetApiBufferFree.call_count, 3)

    def test_rpc_failure_rediscovers_dns_controller_once_and_frees_buffers(self):
        from .directory_search import _read_windows_accounts
        self.api.NetUserEnum.side_effect = [1722, 0]
        self.assertEqual(_read_windows_accounts('BRANCH', dns_domain='branch.example.test'), [])
        self.assertEqual([call.args[0] for call in self.api.NetUserEnum.call_args_list],
                         [r'\\PDC', r'\\dc2.branch.example.test'])
        self.assertEqual(self.api.NetApiBufferFree.call_count, 2)

    def test_pinned_server_and_access_denied_do_not_redirect(self):
        from .directory_search import _read_windows_accounts
        from .windows_directory import WindowsDirectoryError
        self.api.NetUserEnum.side_effect = [1722, 5]
        for server, code in [('pinned.example.test', 1722), ('', 5)]:
            with self.assertRaises(WindowsDirectoryError) as caught:
                _read_windows_accounts('BRANCH', server)
            self.assertEqual(caught.exception.code, code)
        self.api.DsGetDcNameW.assert_not_called()

    def test_rpc_still_unavailable_is_not_an_empty_search(self):
        from .directory_search import _read_windows_accounts
        from .windows_directory import WindowsDirectoryError
        self.api.NetUserEnum.return_value = 1722
        with self.assertRaisesRegex(WindowsDirectoryError, '1722.*точный логин'):
            _read_windows_accounts('BRANCH', dns_domain='branch.example.test')
        self.assertEqual(self.api.NetUserEnum.call_count, 2)


class DirectoryNameTests(SimpleTestCase):
    def test_partial_russian_name_and_latin_login(self):
        from .directory_search import _matches
        rows = [
            {'username': r'daichi\abolshov', 'full_name': ''},
            {'username': r'daichi\test', 'full_name': 'Иван Большаков'},
            {'username': r'daichi\other', 'full_name': 'Bolshev Ivan'},
        ]
        hits = _matches(rows, 'Бол')
        self.assertEqual(hits[0], rows[1])
        self.assertEqual([item['match'] for item in hits[1:]], ['latin', 'latin'])
        self.assertEqual(_matches(rows, 'Большак   Ива'), [rows[1]])
        self.assertEqual(_matches(rows, 'ъьъ'), [])
        self.assertEqual(_matches(rows, 'dai'), [])
        self.assertNotIn('match', rows[0])

    def test_suggestions_are_labels_not_exact_results(self):
        from .directory_search import _matches
        rows = [{'username': r'daichi\abelov', 'full_name': 'Белов Алексей'}]
        self.assertEqual(_matches(rows, 'Бол'), [])
        self.assertEqual(_matches(rows, 'Бол', suggest=True)[0]['match'], 'similar')
        self.assertEqual(_matches(rows, 'Бел', suggest=True), rows)
