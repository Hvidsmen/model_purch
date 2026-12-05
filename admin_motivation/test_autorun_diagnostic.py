import io
import json
from unittest.mock import Mock, patch
from django.core.management import call_command
from django.test import TestCase
from .management.commands.diagnose_motivation_autorun import QUERIES


class AutorunDiagnosticTests(TestCase):
    def test_reads_all_layers_and_closes_without_commit(self):
        connection, cursor = Mock(), Mock()
        cursor.description = [('status',)]
        cursor.fetchall.return_value = [('ok',)]
        output = io.StringIO()
        with patch('admin_motivation.management.commands.diagnose_motivation_autorun.connect_database', return_value=(connection, cursor)):
            call_command('diagnose_motivation_autorun', stdout=output)
        result = json.loads(output.getvalue())
        self.assertTrue(result['read_only'])
        for name in QUERIES:
            self.assertEqual(result[name], [{'status': 'ok'}])
        self.assertEqual(cursor.execute.call_count, len(QUERIES))
        connection.commit.assert_not_called()
        connection.rollback.assert_called_once()
        connection.close.assert_called_once()

    def test_restricted_service_permission_does_not_hide_other_sections(self):
        connection, cursor = Mock(), Mock()
        cursor.description = [('status',)]
        cursor.fetchall.return_value = []
        cursor.execute.side_effect = [None, PermissionError('secret connection string')] + [None] * (len(QUERIES)-2)
        output = io.StringIO()
        with patch('admin_motivation.management.commands.diagnose_motivation_autorun.connect_database', return_value=(connection, cursor)):
            call_command('diagnose_motivation_autorun', stdout=output)
        result = json.loads(output.getvalue())
        self.assertEqual(result['agent_service'], {'unavailable': 'PermissionError'})
        self.assertIn('preparation_history', result)
        self.assertNotIn('secret connection string', output.getvalue())
