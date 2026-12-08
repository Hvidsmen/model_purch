import importlib.util
import json
from unittest import skipUnless
from unittest.mock import patch
from django.test import SimpleTestCase, override_settings
from portal.sqlserver_json import decode_scalar_parameters, install


class JSONScalarParameterTests(SimpleTestCase):
    def test_decodes_unicode_quotes_backslash_control_characters_exactly_once(self):
        values = ['Марка', '测试', 'Марка "А" \\ каталог\nстрока', r'\u041c', '', "O'Brien"]
        encoded = [json.dumps(value) for value in values]
        original = list(encoded)
        self.assertEqual(decode_scalar_parameters(encoded), values)
        self.assertEqual(encoded, original)

    def test_preserves_non_string_json_semantics(self):
        params = ['1', '1.25', 'true', 'false', 'null', '["x"]', '{"x": "y"}']
        self.assertEqual(decode_scalar_parameters(params), params)
        self.assertEqual(decode_scalar_parameters([]), [])

    @override_settings(PORTAL_SQLSERVER_TRIAL=False)
    def test_normal_portal_does_not_import_optional_backend(self):
        self.assertFalse(install())


@skipUnless(importlib.util.find_spec('mssql'), 'Optional trial backend is not installed')
class SQLServerJSONCompilationTests(SimpleTestCase):
    def setUp(self):
        from mssql.base import DatabaseWrapper
        from model_purch.models import ModelDDPRow
        self.connection = DatabaseWrapper({'ENGINE':'mssql','NAME':'Portal_Test','OPTIONS':{}}, alias='json-compile')
        self.connection.sql_server_version = 2019
        self.connection.to_azure_sql_db = False
        self.model = ModelDDPRow

    def compile(self, **filters):
        return self.model.objects.filter(**filters).query.get_compiler(connection=self.connection).as_sql()

    def test_backend_bug_reproduced_and_fix_uses_bound_decoded_unicode(self):
        from mssql import functions
        value = 'Марка "А" \\ каталог\nстрока'
        _, old_params = self.compile(source_data__classification__brand=value)
        self.assertNotEqual(old_params[-1], value)
        with override_settings(PORTAL_SQLSERVER_TRIAL=True), patch.object(functions, 'unquote_json_rhs'):
            self.assertTrue(install())
            sql, params = self.compile(source_data__classification__brand=value)
            self.assertEqual(params[-1], value)
            self.assertIn('JSON_VALUE', sql)
            self.assertIn('%s', sql)
            self.assertNotIn(value, sql)
            install()  # Repeat startup must be idempotent.
            self.assertEqual(self.compile(source_data__classification__brand=value)[1], params)

    def test_in_and_non_string_lookups_keep_parameters(self):
        from mssql import functions
        with patch.object(functions, 'unquote_json_rhs', decode_scalar_parameters):
            _, params = self.compile(source_data__classification__brand__in=['Марка', 'Нет "марки"'])
            self.assertEqual(params[-2:], ('Марка', 'Нет "марки"'))
            for value, expected in ((7,'7'), (True,'true'), ({'brand':'Марка'},json.dumps({'brand':'Марка'}))):
                _, params = self.compile(source_data__classification=value)
                self.assertEqual(params[-1], expected)
