import json
import os
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, override_settings
from portal.application_database import load, config, assert_identity, PROFILE
from portal.sqlserver_json import install
from scripts import portal_database as cutover


def profile(**changes):
    return dict(engine='mssql',server='vm-dwh',database='Portal_Test_Final20261208',run_id='a'*32,trust_certificate=True,**changes)


class ApplicationDatabaseProfileTests(SimpleTestCase):
    def test_absence_keeps_sqlite_invalid_file_never_silently_falls_back(self):
        with TemporaryDirectory() as root:
            self.assertIsNone(load(root))
            path=Path(root)/'.local'/PROFILE;path.parent.mkdir();path.write_text('{broken')
            with self.assertRaises(ImproperlyConfigured):load(root)
            path.write_text(json.dumps(profile()))
            actual=config(load(root))
            self.assertEqual(actual['ENGINE'],'mssql')
            self.assertEqual(actual['HOST'],'vm-dwh')
            self.assertEqual(actual['USER'],'')  # Scheduled Windows identity, no saved passwords.
            self.assertEqual(actual['NAME'],'Portal_Test_Final20261208')

    def test_rejects_corporate_database_connection_injection_and_invalid_markers(self):
        for changes in ({'database':'DataWH'},{'database':'master'},{'server':'vm-dwh;Database=DataWH'},
                        {'run_id':'other'},{'trust_certificate':'yes'},{'engine':'sqlite'}):
            value=profile();value.update(changes)
            with self.assertRaises(ImproperlyConfigured):config(value)

    def test_identity_is_checked_against_database_and_run(self):
        cursor=Mock();connection=Mock(vendor='microsoft')
        connection.cursor.return_value.__enter__=Mock(return_value=cursor)
        connection.cursor.return_value.__exit__=Mock(return_value=False)
        cursor.fetchone.return_value=('Portal_Test_Final20261208','a'*32)
        assert_identity(connection,profile())
        for result in (None,('DataWH','a'*32),('Portal_Test_Final20261208','b'*32)):
            cursor.fetchone.return_value=result
            with self.assertRaises(ImproperlyConfigured):assert_identity(connection,profile())

    @override_settings(PORTAL_SQLSERVER_TRIAL=False, PORTAL_APP_SQLSERVER=True)
    def test_json_fix_is_available_for_real_portal(self):
        from mssql import functions
        with patch.object(functions,'unquote_json_rhs'):
            self.assertTrue(install())
            self.assertEqual(functions.unquote_json_rhs(['"\\u041c\\u0430\\u0440\\u043a\\u0430"']),['Марка'])

    def test_each_new_default_connection_checks_identity_and_closes_on_failure(self):
        from portal.application_database import validate_connection
        connection=Mock(alias='default')
        with override_settings(PORTAL_APP_SQLSERVER=True,PORTAL_APP_DATABASE=profile()), \
             patch('portal.application_database.assert_identity',side_effect=ImproperlyConfigured('wrong database')) as identity:
            with self.assertRaises(ImproperlyConfigured):validate_connection(None,connection)
            connection.close.assert_called_once()
            identity.assert_called_once()
            connection.alias='trial_source'
            validate_connection(None,connection)
            self.assertEqual(identity.call_count,1)

    def test_settings_select_profile_without_trial_restrictions(self):
        import runpy
        with patch('portal.application_database.load', return_value=profile()):
            selected=runpy.run_module('portal.settings_local')
        self.assertEqual(selected['DATABASES']['default']['ENGINE'],'mssql')
        self.assertTrue(selected['PORTAL_APP_SQLSERVER'])
        self.assertFalse(selected.get('PORTAL_SQLSERVER_TRIAL',False))
        self.assertNotIn('portal.sqlserver_trial.TrialIsolationMiddleware',selected['MIDDLEWARE'])
        self.assertNotEqual(selected.get('SESSION_COOKIE_NAME'),'portal_sqltrial_session')

    def test_preparation_does_not_open_sqlite_or_change_fallback_path(self):
        from scripts import prepare_local
        from model_purch.models import ScenarioModel
        with patch('django.setup'), patch('portal.application_database.assert_identity') as identity, \
             patch('django.core.management.call_command') as command, \
             patch.object(ScenarioModel.objects,'count',return_value=7), \
             patch('scripts.portal_update_state.write') as write, \
             patch.object(prepare_local.sqlite3,'connect',side_effect=AssertionError('SQLite must stay untouched')):
            prepare_local.prepare_sqlserver(Path('/retained/db.sqlite3'),profile())
        identity.assert_called_once()
        self.assertEqual([call.args[0] for call in command.call_args_list],['check','migrate','collectstatic'])
        self.assertEqual(write.call_args.args[1],{'database_path':'/retained/db.sqlite3'})


class CutoverTests(SimpleTestCase):
    def setUp(self):
        self.temp=TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.local=self.root/'.local';self.local.mkdir()
        self.source=self.root/'db.sqlite3'
        with sqlite3.connect(self.source) as db:db.execute('CREATE TABLE retained (value TEXT)')
        self.env=patch.dict(os.environ,{'DJANGO_DB_PATH':str(self.source)})
        self.env.start();self.addCleanup(self.env.stop)
        self.workspace=self.root/'trial';self.workspace.mkdir()
        self.write('run.json',dict(server='vm-dwh',database='Portal_Test_Final20261208',run_id='a'*32,source_sqlite=str(self.source)))
        self.write('verified.json',{'passed':True});self.write('probe.json',{'passed':True})

    def write(self,name,value):
        (self.workspace/name).write_text(json.dumps(value),encoding='utf-8')

    def test_no_switch_without_stop_or_matching_source_and_reports(self):
        with self.assertRaises(RuntimeError):cutover.activate(self.workspace,root=self.root)
        self.write('probe.json',{'passed':False})
        with self.assertRaises(RuntimeError):cutover.activate(self.workspace,root=self.root,stopped=True)
        self.assertFalse((self.local/PROFILE).exists())

    def test_failed_live_verification_leaves_sqlite_selected_and_writes_report(self):
        with patch.object(cutover,'verify_live',return_value={'passed':False}):
            with self.assertRaises(RuntimeError):cutover.activate(self.workspace,root=self.root,stopped=True)
        self.assertFalse((self.local/PROFILE).exists())
        self.assertFalse(json.loads((self.workspace/'cutover-verified.json').read_text())['passed'])

    def test_atomic_activation_locks_live_source_and_rollback_preserves_sql_target(self):
        def verify(value,source):
            self.assertEqual(source,self.source)
            with sqlite3.connect(source,timeout=0) as writer:
                with self.assertRaises(sqlite3.OperationalError):writer.execute("INSERT INTO retained VALUES ('blocked')")
            return {'passed':True,'probe':{'passed':True}}
        with patch.object(cutover,'verify_live',side_effect=verify):
            result=cutover.activate(self.workspace,root=self.root,stopped=True,trust=True)
        self.assertEqual(load(self.root),result)
        self.assertTrue((self.local/'sqlite-cutover-reserve.json').exists())
        with self.assertRaises(RuntimeError):cutover.activate(self.workspace,root=self.root,stopped=True)
        with self.assertRaises(RuntimeError):cutover.rollback(root=self.root,stopped=True)
        cutover.rollback(root=self.root,stopped=True,accept_snapshot=True)
        self.assertIsNone(load(self.root))
        self.assertTrue(list(self.local.glob('portal-database-disabled-*.json')))
        with sqlite3.connect(self.source) as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM retained').fetchone()[0],0)


class NativeBackupTests(SimpleTestCase):
    def test_backups_are_parameterized_on_server_and_verified(self):
        from contextlib import nullcontext
        from portal.sqlserver_backups import backup
        cursor=Mock();cursor.nextset.return_value=False
        connection=Mock();connection.ops.quote_name.side_effect=lambda name:'['+name+']'
        connection.cursor.return_value.__enter__=Mock(return_value=cursor)
        connection.cursor.return_value.__exit__=Mock(return_value=False)
        with patch('portal.sqlserver_backups.assert_identity') as identity, \
             patch('portal.sqlserver_backups._backup_options',return_value=''), patch('portal.sqlserver_backups._lock',return_value=nullcontext()), \
             patch('portal.sqlserver_backups._query',return_value=[('D:\\SQLBackups',)]), \
             patch('portal.sqlserver_backups._state',return_value={'format':1,'current':None,'pending':[]}), \
             patch('portal.sqlserver_backups._ensure_directory'), patch('portal.sqlserver_backups._preflight_cleanup'), patch('portal.sqlserver_backups._save'):
            path=backup(connection,profile())
        identity.assert_called_once()
        self.assertTrue(path.startswith(r'T:\SQLBackups\Portal\PortalMigrationBackups-Portal_Test_Final20261208'))
        self.assertTrue(path.endswith('\\backup.bak'))
        commands=[c.args for c in cursor.execute.call_args_list]
        self.assertEqual(commands[0],('BACKUP DATABASE [Portal_Test_Final20261208] TO DISK = %s WITH COPY_ONLY, CHECKSUM',[path]))
        self.assertEqual(commands[1],('RESTORE VERIFYONLY FROM DISK = %s WITH CHECKSUM',[path]))

    def test_failed_native_backup_blocks_migrations_and_empty_plan_skips_backup(self):
        from io import StringIO
        from types import SimpleNamespace
        from django.core.management.base import CommandError
        from django.core.management.commands.migrate import Command as DjangoMigrate
        from model_purch.management.commands import migrate
        connection=SimpleNamespace(vendor='microsoft',settings_dict={'NAME':'Portal_Test_Final20261208'})
        with override_settings(PORTAL_APP_SQLSERVER=True,PORTAL_APP_DATABASE=profile()), \
             patch.object(migrate,'connections',{'default':connection}), \
             patch.object(migrate,'MigrationExecutor') as executor, \
             patch.object(migrate,'metadata_only_plan',return_value=False), \
             patch('portal.sqlserver_backups.backup',side_effect=RuntimeError('backup failed')) as backup, \
             patch.object(DjangoMigrate,'handle') as parent:
            executor.return_value.migration_plan.return_value=[object()]
            with self.assertRaises(CommandError):migrate.Command(stdout=StringIO()).handle(database='default')
            parent.assert_not_called();backup.assert_called_once()
            backup.reset_mock();executor.return_value.migration_plan.return_value=[]
            migrate.Command(stdout=StringIO()).handle(database='default')
            backup.assert_not_called();parent.assert_called_once()
