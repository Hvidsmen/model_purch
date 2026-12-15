from django.test import SimpleTestCase
from .services.calculation_failure import sql_reason


class MissingObjectTests(SimpleTestCase):
    def test_driver_and_worker_log(self):
        for message, name in [
            ("Invalid object name '#share_plan'.", '#share_plan'),
            ('Недопустимое имя объекта "DataWH.motivation.PortalPreparedSales".',
             'DataWH.motivation.PortalPreparedSales'),
            (r"Недопустимое имя объекта \'#share_group_minima\'.", '#share_group_minima'),
        ]:
            with self.subTest(message=message):
                text = "('42S02', '[42S02] [SQL Server]" + message + " (208) (SQLMoreResults)')"
                self.assertIn('Объект ' + name, sql_reason(text))

    def test_no_arbitrary_error_text(self):
        for message in ["Invalid object name 'secret; query'.", "password 'secret'."]:
            reason = sql_reason("('42S02', '[42S02] " + message + " (208) (SQLMoreResults)')")
            self.assertNotIn('secret', reason)
            self.assertIn('SQL 208', reason)
