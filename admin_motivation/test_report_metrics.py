from io import StringIO
from unittest.mock import patch
from django.core.management import call_command
from . import test_shareholder_deals as deals
from django.db import connection
from django.http import QueryDict
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from . import test_shareholder_original_rules as originals, test_sql_plan_forecast as forecasts
from .services import report_metrics as metrics, shareholder_reports as reports
from .services.report_read_models import rebuild
from .services.plan_premium_forecast import load_minimum
from .services.sql_plan_forecast import VERSION


class PaymentMetricsTests(TestCase):
    setUp = originals.OriginalSnapshotTests.setUp

    def test_exact_totals_and_product_filters(self):
        for dataset in ('report_pol', 'eligibility_pol', 'annual_pol'):
            chunk = self.run.chunks.get(dataset=dataset)
            chunk.payload += [dict(r, Марка='B') for r in chunk.payload]
            chunk.save()
        rebuild(self.run)
        self.run.refresh_from_db()
        for filters in ('period=3&currency=RUB&brand=A', 'period=5&currency=RUB',
                        'period=1&period=3&period=5&currency=USD', 'brand=A&brand=B'):
            query = QueryDict('type=Политики&'+filters)
            with patch.object(metrics,'active',return_value=False):
                before = reports.data_for(self.run,query,detailed=False)
            with patch.object(metrics,'active',return_value=True), CaptureQueriesContext(connection) as sql:
                after = reports.data_for(self.run,query,detailed=False)
            for key in ('rows','total','plan_fact','coefficient_plan_fact'):
                self.assertEqual(before[key],after[key],(filters,key))
            self.assertEqual(before['sections'][0]['data']['period_summary'],after['sections'][0]['data']['period_summary'])
            self.assertTrue(any('SUM(' in q['sql'] and 'paid_' in q['sql'] for q in sql))
            self.assertFalse(any('shareholderpremiumread' in q['sql'] and 'payload' in q['sql'] for q in sql))

    def test_status_uses_current_run_without_writes(self):
        rebuild(self.run)
        out = StringIO()
        with CaptureQueriesContext(connection) as sql:
            call_command('build_report_read_models',run_id=str(self.run.pk),status=True,stdout=out)
        self.assertIn('Premium: 5 / 5',out.getvalue())
        self.assertIn(metrics.VERSION,out.getvalue())
        self.assertFalse(any(q['sql'].startswith(('INSERT','UPDATE','DELETE')) for q in sql))

    def test_personal_totals_and_details(self):
        rebuild(self.run)
        self.run.refresh_from_db()
        query=QueryDict('type=Политики&period=3&currency=RUB')
        for options in (dict(personal=True,include_lifetime_total=True),dict(defer_detail=True)):
            with patch.object(metrics,'active',return_value=False):
                before=reports.data_for(self.run,query,**options)
            with patch.object(metrics,'active',return_value=True):
                after=reports.data_for(self.run,query,**options)
            for key in ('rows','lifetime_total','lifetime_breakdown','total','sections'):
                self.assertEqual(before[key],after[key])

    def test_no_rounding(self):
        self.assertEqual(metrics.project('report_pol',{'СуммаМотивацииUSD':'0.0000000000000000001'}),{})


class MinimumMetricsTests(TestCase):
    setUp = forecasts.SQLForecastReadTests.setUp

    def test_missing_values_and_annual_scope(self):
        self.run.metadata['forecast_materialized_version']=VERSION
        self.run.save()
        chunk=self.run.chunks.get(dataset='forecast_plan_pol')
        row=chunk.payload[0]
        chunk.payload=[dict(row,Квартал=q,MinimumQuarterUSD='8.25',MinimumAnnualUSD=v) for q,v in [(1,'2'),(1,'3'),(2,None)]]
        chunk.save()
        rebuild(self.run)
        self.run.refresh_from_db()
        query=QueryDict('currency=USD')
        args=(self.run,query,['1','5'],['Политики'])
        with patch.object(metrics,'active',return_value=False):
            before=load_minimum(*args,compact=True)
        with patch.object(metrics,'active',return_value=True), CaptureQueriesContext(connection) as sql:
            after=load_minimum(*args,compact=True)
        self.assertEqual(before,after)
        self.assertTrue(after)
        self.assertTrue(all('payload' not in q['sql'] for q in sql))




class DealMetricsTests(TestCase):
    setUp = deals.ClosedDealsTests.setUp
    save = deals.ClosedDealsTests.save
    query = deals.ClosedDealsTests.query

    def test_only_one_page_is_loaded_and_totals_cover_all_pages(self):
        from .services.shareholder_deals import build
        self.save([dict(self.row,Номер=str(i)) for i in range(500,600)],sequence=1)
        query = self.query('&page=2')
        expected = build(self.run,query)
        rebuild(self.run)
        self.run.refresh_from_db()
        with patch.object(metrics,'active',return_value=True), CaptureQueriesContext(connection) as sql:
            actual = build(self.run,query)
        self.assertEqual(expected,actual)
        reads=[q['sql'] for q in sql if 'payload' in q['sql']]
        self.assertEqual(len(reads),1)
        if connection.vendor == 'sqlite':
            self.assertIn('LIMIT 50 OFFSET 50',reads[0])
        else:
            self.assertIn('OFFSET',reads[0])
