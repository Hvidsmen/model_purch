import io,json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch,MagicMock
from django.test import SimpleTestCase,TestCase
from django.core.management import call_command
from django.core.exceptions import ValidationError
from django.contrib.auth.models import Group,User
from portal.trial_stream_json import objects


class BoundedReader(io.StringIO):
    def read(self,size=-1):
        if size<0:raise AssertionError('Unbounded read')
        return super().read(size)


class StreamParserTests(SimpleTestCase):
    def test_chunk_boundaries_escaping_unicode_nested_json_and_numbers(self):
        source=[{'model':'test.x','pk':10,'fields':{'text':'Привет 🐈 " \\ ] }','json':{'list':[None,True,1.2]},'large':'x'*200}}, {'pk':2}]
        for size in (1,3,17,1024):
            self.assertEqual(list(objects(BoundedReader(json.dumps(source,ensure_ascii=False)),size)),source)
        self.assertEqual(list(objects(BoundedReader(' [] '),1)),[])

    def test_malformed_export_is_rejected(self):
        for value in ('','{}','[{},]','[{','[{}]x','[{} {}]'):
            with self.subTest(value=value),self.assertRaises(ValueError):list(objects(BoundedReader(value),2))


class StreamLoadTests(TestCase):
    def guard(self):
        connection=MagicMock()
        connection.cursor.return_value.__enter__.return_value.fetchone.return_value=('loading',)
        return patch('base.management.commands.sqlserver_trial_load.require_trial',return_value=connection)

    def test_uses_django_fixture_identity_and_m2m_handling(self):
        with TemporaryDirectory() as folder:
            path=Path(folder)/'data.json'
            path.write_text(json.dumps([
                {'model':'auth.group','pk':918,'fields':{'name':'Проверка','permissions':[]}},
                {'model':'auth.user','pk':919,'fields':{'username':'trial-stream','password':'!','groups':[918],'user_permissions':[]}}]),encoding='utf-8')
            with self.guard():call_command('sqlserver_trial_load',str(path),verbosity=0)
        self.assertEqual(User.objects.get(pk=919).groups.get().pk,918)

    def test_incomplete_export_rolls_back_already_read_objects(self):
        with TemporaryDirectory() as folder:
            path=Path(folder)/'data.json'
            path.write_text('[{"model":"auth.group","pk":918,"fields":{"name":"rollback","permissions":[]}},',encoding='utf-8')
            with self.guard(),self.assertRaises(Exception):call_command('sqlserver_trial_load',str(path),verbosity=0)
        self.assertFalse(Group.objects.filter(pk=918).exists())

    def test_production_settings_cannot_import(self):
        with self.assertRaises(ValidationError):call_command('sqlserver_trial_load','missing.json',verbosity=0)
