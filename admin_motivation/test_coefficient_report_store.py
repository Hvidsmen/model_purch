from copy import deepcopy
from decimal import Decimal as D
from unittest.mock import patch
from django.test import TestCase
from django.http import QueryDict
from django.urls import reverse
from django.core.cache import cache
from django.core.management import call_command
from . import test_plan_premium_forecast as fixtures
from .services import how_calculated
from .services.report_read_models import rebuild
from .services.coefficient_report_store import build,read,ready,hydrate
from .models import CoefficientReportSummary,CoefficientReportDetail


class CoefficientStoreTests(TestCase):
    setUp=fixtures.PlanForecastSnapshotTests.setUp

    def prepare(self):
        rebuild(self.run)
        build(self.run)
        self.run.refresh_from_db()

    def query(self,currency='USD'):
        return QueryDict('subdivision=A&author=One&type=Политики&currency='+currency)

    def test_saved_compact_table_matches_reference_in_both_currencies(self):
        expected={currency:how_calculated.report(self.run,self.query(currency),'coefficients',['Политики']) for currency in ('USD','RUB')}
        self.prepare();self.assertTrue(ready(self.run))
        for currency in expected:
            actual=read(self.run,self.query(currency),['Политики'])
            summary=CoefficientReportSummary.objects.get(calculation=self.run,subdivision='A',author='One',kind='Политики',currency=currency)
            compact=deepcopy(expected[currency])
            for person in compact:
                for index,position in enumerate(person['positions']):
                    details=position.pop('details')
                    stored=CoefficientReportDetail.objects.get(summary=summary,position=index).payload
                    for item in stored:
                        for field in ('plan','premium'):item[field]=None if item[field] is None else D(item[field])
                        item['rates']=tuple(None if value is None else D(value) for value in item['rates'])
                    self.assertEqual(stored,details)
                    position['detail_url']=reverse('motivation_coefficient_details',args=[self.run.pk,summary.pk,index])
            self.assertEqual(actual,compact)

    def test_separate_quarters_and_combined_year_match_reference(self):
        from .models import ShareholderSnapshot
        self.run.scenario='separate';self.run.save()
        ShareholderSnapshot.objects.create(calculation=self.run,mode='separate',dataset='forecast_plan_pol',sequence=0,payload=[fixtures.plan(СуммаПланUSD='2000'),fixtures.plan(Квартал=2,Марка='Other',СуммаПланUSD='3000')])
        fixtures.materialize_fixture(self)
        expected=how_calculated.report(self.run,self.query(),'coefficients',['Политики'])
        self.prepare()
        actual=read(self.run,self.query(),['Политики'])
        self.assertEqual(actual[0]['plan'],expected[0]['plan'])
        self.assertEqual(actual[0]['quarter'],expected[0]['quarter'])
        self.assertEqual(actual[0]['annual'],expected[0]['annual'])
        self.assertEqual(actual[0]['minimum'],expected[0]['minimum'])

    def test_unknown_rub_rate_stays_unknown_in_stored_summary(self):
        self.run.configuration['forecast_usd_rub']=None;self.run.save()
        fixtures.materialize_fixture(self)
        self.prepare()
        person=read(self.run,self.query('RUB'),['Политики'])[0]
        self.assertIsNone(person['minimum'])
        self.assertIsNone(person['turnover_percent'])
        self.assertTrue(person['plan']>0)

    def test_cold_page_uses_summary_after_cache_clear_without_rebuilding(self):
        self.prepare();cache.clear()
        with patch.object(how_calculated,'report',side_effect=AssertionError('No runtime aggregation')),patch.object(how_calculated,'load_minimum',side_effect=AssertionError('No raw plan loads')):
            response=self.client.get(reverse('motivation_how_calculated',args=[self.run.pk]),self.query())
        self.assertEqual(response.status_code,200)
        self.assertTrue(response.context['people'])
        self.assertContains(response,'data-coefficient-details=')
        self.assertNotContains(response,'(строк:')
        self.assertTrue(all('details' not in p for person in response.context['people'] for p in person['positions']))
        url=response.context['people'][0]['positions'][0]['detail_url']
        detail=self.client.get(url)
        self.assertEqual(detail.status_code,200)
        self.assertIn('Квартал',detail.json()['html'])

    def test_page_does_not_load_the_large_calculation_configuration_or_raw_plans(self):
        from django.db.models import JSONField
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        self.run.configuration['large_frozen_matrix']=['private-rate']*1000;self.run.save()
        self.prepare()
        original=JSONField.from_db_value
        def convert(field,value,expression,db):
            if field.model.__name__=='ShareholderCalculation':raise AssertionError('Full calculation JSON must not be loaded')
            return original(field,value,expression,db)
        with patch.object(JSONField,'from_db_value',convert),patch.object(how_calculated,'format_rows',side_effect=AssertionError('No matrix grouping on GET')),CaptureQueriesContext(connection) as queries:
            response=self.client.get(reverse('motivation_how_calculated',args=[self.run.pk]),self.query())
        self.assertEqual(response.status_code,200)
        self.assertFalse(any('shareholderforecastread' in row['sql'] or 'shareholdersnapshot' in row['sql'] for row in queries))

    def test_missing_compact_table_does_not_fall_back_to_slow_archive(self):
        with patch.object(how_calculated,'report',side_effect=AssertionError('No fallback')),patch.object(how_calculated,'employee_links',side_effect=AssertionError('No full archive choices')):
            response=self.client.get(reverse('motivation_how_calculated',args=[self.run.pk]),self.query())
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.context['people'],[])
        self.assertContains(response,'Компактная таблица для этого расчёта ещё не подготовлена')

    def test_rebuild_is_atomic_idempotent_and_keeps_source_money(self):
        self.prepare()
        before=list(self.run.chunks.values_list('dataset','payload'))
        amounts=read(self.run,self.query(),['Политики'])
        count=CoefficientReportSummary.objects.filter(calculation=self.run).count()
        with patch.object(CoefficientReportDetail.objects,'bulk_create',side_effect=RuntimeError('Interrupted')):
            with self.assertRaises(RuntimeError):build(self.run)
        self.run.refresh_from_db();self.assertTrue(ready(self.run))
        self.assertEqual(read(self.run,self.query(),['Политики']),amounts)
        build(self.run)
        self.assertEqual(CoefficientReportSummary.objects.filter(calculation=self.run).count(),count)
        self.assertEqual(list(self.run.chunks.values_list('dataset','payload')),before)

    def test_command_builds_the_existing_snapshot_without_dwh(self):
        rebuild(self.run);self.run.refresh_from_db()
        with patch('admin_motivation.conns.connect_database',side_effect=AssertionError('No DWH')):
            call_command('build_coefficient_report',run_id=str(self.run.pk),verbosity=0)
        self.run.refresh_from_db();self.assertTrue(ready(self.run))


from . import test_shareholder_role_access as access_fixtures


class CoefficientStoreScopeTests(TestCase):
    setUp=access_fixtures.ShareholderRoleAccessTests.setUp
    login_role=access_fixtures.ShareholderRoleAccessTests.login_role

    def test_summary_detail_and_currency_permissions_are_applied_before_returning_data(self):
        from base.access import POLITICIAN
        from .models import ShareholderSnapshot
        from .test_shareholder_role_access import OWN,OTHER
        from .services.plan_premium_forecast import VERSION
        self.run.metadata['plan_forecast_version']=VERSION
        self.run.configuration.update(quarter_share='80',year_share='20',forecast_usd_rub='90');self.run.save()
        for kind,tag in [('Политики','pol'),('Продажи','sales')]:
            ShareholderSnapshot.objects.create(calculation=self.run,mode='combined',dataset='forecast_plan_'+tag,sequence=0,payload=[fixtures.plan(Подразделение=branch,АвторСделки=author,ТипКоэф=kind) for branch in ('A','B') for author in (OWN,OTHER)])
        rebuild(self.run);build(self.run);self.run.refresh_from_db()
        self.login_role(POLITICIAN)
        url=reverse('motivation_how_calculated',args=[self.run.pk])
        response=self.client.get(url,{'subdivision':'A','author':OWN,'type':'Политики','currency':'USD'})
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.context['query']['currency'],'RUB')
        self.assertEqual([(p['branch'],p['author'],p['kind']) for p in response.context['people']],[('A',OWN,'Политики')])
        self.assertNotContains(response,OTHER)
        self.assertEqual(self.client.get(response.context['people'][0]['positions'][0]['detail_url']).status_code,200)
        for query in ({'author':OTHER},{'subdivision':'B'},{'type':'Продажи'}):self.assertEqual(self.client.get(url,query).status_code,403)
        for summary in CoefficientReportSummary.objects.filter(calculation=self.run):
            detail=reverse('motivation_coefficient_details',args=[self.run.pk,summary.pk,0])
            expected=200 if (summary.subdivision,summary.author,summary.kind,summary.currency)==('A',OWN,'Политики','RUB') else 404
            self.assertEqual(self.client.get(detail).status_code,expected)
