from contextlib import ExitStack, nullcontext
from copy import deepcopy
from io import StringIO
import json
from types import SimpleNamespace
from unittest.mock import Mock, patch
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, override_settings
from portal import sqlserver_backups as service


OLD='a'*32
NEW='b'*32
FAILED='c'*32
ROOT='T:\\SQLBackups\\Portal\\PortalMigrationBackups-Portal_Test_Final'
PROFILE={'database':'Portal_Test_Final','run_id':'d'*32}


class RotationTests(SimpleTestCase):
    def setUp(self):
        self.stack=ExitStack();self.addCleanup(self.stack.close)
        self.cursor=Mock();self.connection=Mock()
        self.connection.get_autocommit.return_value=True
        self.connection.ops.quote_name.side_effect=lambda name:'['+name+']'
        self.connection.cursor.return_value.__enter__=Mock(return_value=self.cursor)
        self.connection.cursor.return_value.__exit__=Mock(return_value=False)
        def mock(name, **kwargs):
            return self.stack.enter_context(patch.object(service,name,**kwargs))
        self.options=mock('_backup_options',return_value=', COMPRESSION')
        self.identity=mock('assert_identity')
        self.lock=mock('_lock',side_effect=lambda *a:nullcontext())
        self.query=mock('_query',return_value=[('D:\\SQLBackups',)])
        self.registry=mock('_state',return_value={'format':1,'root':ROOT,'current':OLD,'pending':[FAILED]})
        self.directory=mock('_ensure_directory')
        self.preflight=mock('_preflight_cleanup')
        self.uuid=mock('uuid4',return_value=SimpleNamespace(hex=NEW))
        self.events=[];self.saved=[]
        self.execute=mock('_execute',side_effect=lambda cursor,sql,params:self.events.append(('sql',sql)))
        def save(cursor,state):
            self.saved.append(deepcopy(state));self.events.append(('save',deepcopy(state)))
        self.save=mock('_save',side_effect=save)
        self.remove=mock('_remove_owned',side_effect=lambda cursor,root,token,current:self.events.append(('remove',token)))

    def test_switch_drive_only_after_verification_and_registration(self):
        old_root = r'C:\Backup\PortalMigrationBackups-Portal_Test_Final'
        old = {'format':1,'root':old_root,'current':OLD,'pending':[FAILED]}
        self.query.return_value = [(r'C:\Backup',)]
        self.registry.return_value = {'format':1,'root':ROOT,'current':None,'pending':[],'legacy':old}
        path = service.backup(self.connection, PROFILE)
        self.assertTrue(path.startswith('T:\\'))
        self.registry.assert_called_once_with(self.cursor, ROOT, old_root)
        self.assertEqual(self.saved[0]['legacy']['current'], OLD)
        self.assertNotIn('legacy', self.saved[-1])
        self.assertEqual([c.args[1:3] for c in self.remove.call_args_list], [(old_root, FAILED),(old_root, OLD)])
        self.assertEqual([e[0] for e in self.events[:4]], ['sql','sql','save','remove'])

    def test_legacy_cleanup_failure_retries_only_registered_tokens(self):
        old_root = r'C:\Backup\PortalMigrationBackups-Portal_Test_Final'
        old = {'format':1,'root':old_root,'current':OLD,'pending':[FAILED]}
        self.registry.return_value = {'format':1,'root':ROOT,'current':None,'pending':[],'legacy':old}
        self.remove.side_effect = [None, RuntimeError('busy')]
        with self.assertLogs(service.logger, level='WARNING'):
            service.backup(self.connection, PROFILE)
        self.assertEqual(self.saved[-1]['current'], NEW)
        self.assertEqual(self.saved[-1]['legacy']['pending'], [])
        self.registry.return_value = deepcopy(self.saved[-1])
        self.uuid.return_value = SimpleNamespace(hex='e'*32)
        self.remove.reset_mock()
        self.remove.side_effect = None
        service.backup(self.connection, PROFILE)
        self.assertEqual([c.args[1:3] for c in self.remove.call_args_list], [(ROOT, NEW),(old_root, OLD)])
        self.assertNotIn('legacy', self.saved[-1])

    def test_unavailable_drive_does_not_fall_back(self):
        self.directory.side_effect = RuntimeError('access denied')
        with self.assertRaises(RuntimeError):
            service.backup(self.connection, PROFILE)
        self.execute.assert_not_called()
        self.remove.assert_not_called()
        self.save.assert_not_called()

    def test_failed_switch_keeps_old_copy_and_tracks_new_partial_separately(self):
        old_root = r'C:\Backup\PortalMigrationBackups-Portal_Test_Final'
        old = {'format':1,'root':old_root,'current':OLD,'pending':[]}
        self.registry.return_value = {'format':1,'root':ROOT,'current':None,'pending':[],'legacy':old}
        self.execute.side_effect = [None, RuntimeError('verification failed')]
        with self.assertRaises(RuntimeError):
            service.backup(self.connection, PROFILE)
        self.remove.assert_not_called()
        self.assertEqual(self.saved[-1]['legacy'], old)
        self.assertEqual(self.saved[-1]['pending'], [NEW])

    def test_verify_then_register_then_delete_only_owned_old_copies(self):
        path=service.backup(self.connection,PROFILE)
        self.assertEqual(path,ROOT+'\\'+NEW+'\\backup.bak')
        self.assertEqual(self.saved[0]['current'],NEW)
        self.assertEqual(self.saved[0]['pending'],[FAILED,OLD])
        self.assertEqual(self.saved[-1]['pending'],[])
        verified=next(i for i,e in enumerate(self.events) if e[0]=='sql' and e[1].startswith('RESTORE VERIFYONLY'))
        first_delete=next(i for i,e in enumerate(self.events) if e[0]=='remove')
        self.assertLess(verified,first_delete)
        self.assertEqual([call.args[2] for call in self.remove.call_args_list],[FAILED,OLD])
        self.assertTrue(all(call.args[1]==ROOT and call.args[3]==NEW for call in self.remove.call_args_list))

    def test_failed_backup_or_verification_never_deletes_previous_verified_copy(self):
        for stage in ('BACKUP DATABASE','RESTORE VERIFYONLY'):
            with self.subTest(stage=stage):
                self.remove.reset_mock();self.saved.clear()
                def execute(cursor,sql,params):
                    if sql.startswith(stage):raise RuntimeError('failed')
                self.execute.side_effect=execute
                with self.assertRaises(RuntimeError):service.backup(self.connection,PROFILE)
                self.remove.assert_not_called()
                self.assertEqual(self.saved[-1]['current'],OLD)
                self.assertEqual(self.saved[-1]['pending'],[FAILED,NEW])

    def test_cleanup_failure_keeps_verified_copy_and_tracks_retry(self):
        self.remove.side_effect=RuntimeError('permission denied')
        with self.assertLogs(service.logger,level='WARNING'):
            path=service.backup(self.connection,PROFILE)
        self.assertEqual(path,ROOT+'\\'+NEW+'\\backup.bak')
        self.assertEqual(self.saved[-1]['current'],NEW)
        self.assertEqual(self.saved[-1]['pending'],[FAILED,OLD])
        self.registry.return_value=deepcopy(self.saved[-1])
        self.uuid.return_value=SimpleNamespace(hex='e'*32)
        self.remove.side_effect=None
        service.backup(self.connection,PROFILE)
        self.assertEqual(self.saved[-1]['pending'],[])
        self.assertEqual(self.saved[-1]['current'],'e'*32)

    def test_failed_registry_save_forbids_cleanup(self):
        self.save.side_effect=RuntimeError('registry write failed')
        with self.assertRaises(RuntimeError):service.backup(self.connection,PROFILE)
        self.remove.assert_not_called()

    def test_first_copy_does_not_discover_or_delete_legacy_or_admin_backups(self):
        self.registry.return_value={'format':1,'root':ROOT,'current':None,'pending':[]}
        service.backup(self.connection,PROFILE)
        self.remove.assert_not_called()
        self.directory.assert_any_call(self.cursor,ROOT+'\\'+NEW,fresh=True)
        self.assertEqual(self.query.call_count,1)  # Only the default location, not a backup-history scan.

    def test_transaction_identity_and_excessive_pending_entries_stop_before_backup(self):
        self.connection.get_autocommit.return_value=False
        with self.assertRaises(RuntimeError):service.backup(self.connection,PROFILE)
        self.identity.assert_not_called()
        self.connection.get_autocommit.return_value=True
        self.registry.return_value={'format':1,'root':ROOT,'current':OLD,'pending':[format(i,'032x') for i in range(32)]}
        with self.assertRaises(RuntimeError):service.backup(self.connection,PROFILE)
        self.execute.assert_not_called();self.remove.assert_not_called()


class OwnershipTests(SimpleTestCase):
    def test_legacy_registry_must_match_instance_default(self):
        old_root = r'C:\Backup\PortalMigrationBackups-Portal_Test_Final'
        old = {'format':1,'root':old_root,'current':OLD,'pending':[]}
        wrapped = {'format':1,'root':ROOT,'current':None,'pending':[],'legacy':old}
        for value in (old, wrapped):
            with patch.object(service,'_query',return_value=[(json.dumps(value),)]):
                self.assertEqual(service._state(Mock(), ROOT, old_root), wrapped)
                with self.assertRaises(RuntimeError):
                    service._state(Mock(), ROOT, r'C:\Other')

    def test_registry_rejects_wrong_root_unowned_paths_duplicates_and_invalid_json(self):
        valid={'format':1,'root':ROOT,'current':OLD,'pending':[FAILED]}
        invalid=[{**valid,'root':'D:\\AdminBackups'}, {**valid,'current':'..'},
                 {**valid,'pending':['D:\\admin.bak']}, {**valid,'pending':[OLD]},
                 {**valid,'pending':[FAILED,FAILED]}, {k:v for k,v in valid.items() if k!='current'},
                 {**valid,'pending':'all'}, {**valid,'format':True}, []]
        for value in invalid:
            with self.subTest(value=value),patch.object(service,'_query',return_value=[(json.dumps(value),)]):
                with self.assertRaises(RuntimeError):service._state(Mock(),ROOT)
        with patch.object(service,'_query',return_value=[('not json',)]):
            with self.assertRaises(RuntimeError):service._state(Mock(),ROOT)
        with patch.object(service,'_query',return_value=[(json.dumps(valid),)]):
            self.assertEqual(service._state(Mock(),ROOT),valid)

    def test_cleanup_api_is_preflighted_only_in_empty_fresh_directory(self):
        cursor=Mock();folder=ROOT+'\\'+NEW
        with patch.object(service,'_files',return_value=[]),patch.object(service,'_execute') as execute:
            service._preflight_cleanup(cursor,folder)
            self.assertEqual(execute.call_args.args[2],[folder])
            self.assertIn('xp_delete_file',execute.call_args.args[1])
        with patch.object(service,'_files',return_value=['backup.bak']),patch.object(service,'_execute') as execute:
            with self.assertRaises(RuntimeError):service._preflight_cleanup(cursor,folder)
            execute.assert_not_called()

    def test_only_exact_old_private_folder_is_deleted_and_empty_folder_is_idempotent(self):
        cursor=Mock()
        with patch.object(service,'_files',side_effect=[['backup.bak','notes.txt'],[]]),patch.object(service,'_execute') as execute:
            service._remove_owned(cursor,ROOT,OLD,NEW)
            sql,params=execute.call_args.args[1:]
            self.assertIn('xp_delete_file',sql)
            self.assertEqual(params,[ROOT+'\\'+OLD])
            self.assertTrue(sql.endswith(', 0'))  # Never recursive.
        with patch.object(service,'_files',return_value=[]),patch.object(service,'_execute') as execute:
            service._remove_owned(cursor,ROOT,OLD,NEW)
            execute.assert_not_called()

    def test_current_unowned_or_admin_file_never_deleted_and_failed_deletion_detected(self):
        cursor=Mock()
        with patch.object(service,'_execute') as execute:
            for token in (NEW,'..','*','D:\\admin.bak'):
                with self.assertRaises(RuntimeError):service._remove_owned(cursor,ROOT,token,NEW)
            with patch.object(service,'_files',return_value=['backup.bak','admin.bak']):
                with self.assertRaises(RuntimeError):service._remove_owned(cursor,ROOT,OLD,NEW)
            execute.assert_not_called()
            with patch.object(service,'_files',return_value=['backup.bak']):
                with self.assertRaises(RuntimeError):service._remove_owned(cursor,ROOT,OLD,NEW)

    def test_directory_creation_does_not_overwrite_existing_files_or_folders(self):
        with patch.object(service,'_query',return_value=[(0,1)]),patch.object(service,'_execute') as execute:
            service._ensure_directory(Mock(),ROOT)
            execute.assert_not_called()
            with self.assertRaises(RuntimeError):service._ensure_directory(Mock(),ROOT,fresh=True)
        with patch.object(service,'_query',return_value=[(1,0)]):
            with self.assertRaises(RuntimeError):service._ensure_directory(Mock(),ROOT)
        with patch.object(service,'_query',return_value=[(0,0)]),patch.object(service,'_execute') as execute:
            cursor=Mock();service._ensure_directory(cursor,ROOT,fresh=True)
            execute.assert_called_once_with(cursor,'EXEC master.sys.xp_create_subdir %s',[ROOT])

    def test_session_lock_is_exclusive_released_on_error_and_busy_lock_rejected(self):
        cursor=Mock()
        with patch.object(service,'_query',return_value=[(0,)]),patch.object(service,'_execute') as execute:
            with self.assertRaises(ValueError):
                with service._lock(cursor,'Portal_Test_Final'):raise ValueError('backup failed')
            self.assertIn('sp_releaseapplock',execute.call_args.args[1])
        with patch.object(service,'_query',return_value=[(-1,)]),patch.object(service,'_execute') as execute:
            with self.assertRaises(RuntimeError):
                with service._lock(cursor,'Portal_Test_Final'):pass
            execute.assert_not_called()

    def test_odbc_messages_are_drained_and_query_skips_non_row_results(self):
        cursor=Mock();cursor.description=None;cursor.fetchall.return_value=[('result',)]
        advanced=[]
        def advance():
            if advanced:return False
            advanced.append(True);cursor.description=('value',)
            return True
        cursor.nextset.side_effect=advance
        self.assertEqual(service._query(cursor,'SELECT %s',['value']),[('result',)])
        cursor.execute.assert_called_once_with('SELECT %s',['value'])
        cursor.nextset.side_effect=[True,True,False]
        service._execute(cursor,'BACKUP DATABASE [portal]',[])


class BackupCommandTests(SimpleTestCase):
    @override_settings(PORTAL_APP_SQLSERVER=False)
    def test_sqlite_and_trial_are_rejected(self):
        with self.assertRaises(CommandError):call_command('backup_portal_database')
        with override_settings(PORTAL_APP_SQLSERVER=True,PORTAL_SQLSERVER_TRIAL=True):
            with self.assertRaises(CommandError):call_command('backup_portal_database')

    @override_settings(PORTAL_APP_SQLSERVER=True,PORTAL_SQLSERVER_TRIAL=False,PORTAL_APP_DATABASE=PROFILE)
    def test_manual_backup_uses_same_rotation_without_running_migrations(self):
        out=StringIO()
        with patch('model_purch.management.commands.backup_portal_database.backup',return_value='server/backup.bak') as backup:
            call_command('backup_portal_database',stdout=out)
        self.assertEqual(backup.call_args.args[1],PROFILE)
        self.assertIn('Копия MSSQL проверена',out.getvalue())


class BackupVolumeTests(SimpleTestCase):
    def test_capacity_checked_on_server_and_compression_by_edition(self):
        for edition, options in [('Standard Edition (64-bit)', ', COMPRESSION'),
                                 ('Enterprise Edition', ', COMPRESSION'), ('Express Edition', '')]:
            with patch.object(service, '_query', side_effect=[
                [('G', 75000), ('T', 350000)], [(64*1024*128, edition)]
            ]):
                self.assertEqual(service._backup_options(Mock()), options)

    def test_no_backup_when_t_is_missing_or_too_small(self):
        for drives in [[('G', 350000)], [('T', 64000), ('E', 350000)]]:
            with patch.object(service, '_query', side_effect=[drives, [(64*1024*128, 'Standard')]]):
                with self.assertRaisesRegex(RuntimeError, 'T:'):
                    service._backup_options(Mock())

    def test_transition_from_g_preserves_pending_and_nested_default(self):
        old_root = r'C:\Backup\PortalMigrationBackups-Portal_Test_Final'
        default = dict(format=1, root=old_root, current='e'*32, pending=[])
        old = dict(format=1, root='G'+ROOT[1:], current=OLD, pending=[FAILED], legacy=default)
        expected = dict(format=1, root=ROOT, current=None, pending=[], legacy=old)
        for value in (old, expected):
            with patch.object(service, '_query', return_value=[(json.dumps(value),)]):
                self.assertEqual(service._state(Mock(), ROOT, old_root), expected)
                with self.assertRaises(RuntimeError):
                    service._state(Mock(), ROOT, r'C:\Wrong')
