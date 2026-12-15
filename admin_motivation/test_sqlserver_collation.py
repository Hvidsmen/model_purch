from types import SimpleNamespace
from unittest.mock import patch

from django.db import connection
from django.db.models import QuerySet
from django.http import QueryDict
from django.test import SimpleTestCase

from .models import ShareholderCalculation, ShareholderDealRead
from .services import published_periods, report_metrics


class SQLServerCollationTests(SimpleTestCase):
    def capture(self, action):
        sql = []

        def compile_only(rows):
            statement, _ = rows.query.get_compiler(connection=connection).as_sql()
            sql.append(statement)
            return iter(())

        with patch.object(report_metrics, 'connection', SimpleNamespace(vendor='microsoft')), \
                patch.object(connection.features, 'allows_group_by_select_index', False), \
                patch.object(connection.ops, 'quote_name', side_effect=lambda name: '['+name+']'), \
                patch.object(QuerySet, '__iter__', compile_only), patch.object(QuerySet, '__len__', return_value=0):
            action()
        return sql

    def check_collation(self, sql):
        self.assertIn('COLLATE Latin1_General_100_BIN2', sql)
        self.assertNotIn('COLLATE [', sql)

    def test_employee_reconciliation_select_and_group_by(self):
        run = ShareholderCalculation(scenario='combined')
        query, = self.capture(lambda: published_periods.sql_totals(run, 'pol', {}))
        for part in query.split(' GROUP BY '):
            self.check_collation(part)
            self.assertIn('DATALENGTH(', part)
        self.assertIn(' GROUP BY ', query)
        for field in published_periods.MONEY:
            self.assertIn('[total_'+field+']', query)

    def test_deal_totals_and_ordering(self):
        run = ShareholderCalculation(scenario='combined')
        with patch.object(report_metrics, 'active', return_value=True):
            totals, page = self.capture(lambda: report_metrics.deal_page(
                run, 'Политики', QueryDict('subdivision=A&brand=B'), ShareholderDealRead.objects.all()))
        self.check_collation(totals)
        self.check_collation(page.split(' ORDER BY ')[1])

    def test_distinct_deal_column_choices(self):
        from .services import deal_column_choices_sql as menu

        def compile_only(rows, **kwargs):
            sql, _ = rows.query.get_compiler(connection=connection).as_sql()
            self.check_collation(sql)
            self.assertIn('SELECT DISTINCT', sql)
            return iter(())

        query = QueryDict('_column_choices=11&subdivision=A&type=Политики')
        with patch.object(menu, 'connection', SimpleNamespace(vendor='microsoft')), \
                patch.object(connection.ops, 'quote_name', side_effect=lambda name: '['+name+']'), \
                patch('admin_motivation.services.shareholder_deals.scoped_rows',
                      return_value=ShareholderDealRead.objects.all()), \
                patch.object(QuerySet, 'iterator', autospec=True, side_effect=compile_only) as fetch:
            menu.column_choices(ShareholderCalculation(), query, {'StartDate':None, 'EndDate':None})
            fetch.assert_called_once()
