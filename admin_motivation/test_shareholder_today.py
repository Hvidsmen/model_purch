from decimal import Decimal as D
from unittest.mock import patch
from django.test import TestCase,SimpleTestCase
from django.http import QueryDict
from . import test_shareholders as fixtures
from . import test_shareholder_role_access as access_fixtures
from .services.shareholder_today import progress
from .services.reports_next import period_code
from base.access import POLITICIAN


class TodayReportTests(TestCase):
    setUp=fixtures.SnapshotTests.setUp
    url=fixtures.SnapshotTests.url

    def test_saved_money_matches_personal_report_both_currencies_without_live_sql(self):
        with patch('admin_motivation.conns.connect_database',side_effect=AssertionError('Live SQL forbidden')):
            for currency in ('USD','RUB'):
                query={'author':'Иванов','type':'Политики','subdivision':'Д-Москва','period':['1','5'],'currency':currency}
                today=self.client.get(self.url('today'),query)
                mine=self.client.get(self.url('mine'),{**query,'period':['1','2','3','4','5']})
                self.assertEqual(today.status_code,200)
                self.assertEqual(today.context['presentation']['total'],mine.context['presentation']['total'])
                self.assertContains(today,'На сегодня')
                self.assertNotContains(today,'nr-personal-horizontal')
                self.assertContains(today,'shareholder_today.css?v=period-wrap-v2')
                self.assertNotContains(today,'Сделки учитываются по исходным авторам')
                self.assertNotContains(today,'Фильтры применяются к показу и Excel')
                self.assertContains(today,'20.11.2026')
                self.assertNotContains(today,'Данные о фактических выплатах не представлены')
                self.assertNotContains(today,'выполнение одной цели не гарантирует премию')
                self.assertNotContains(today,'Иван Петров')
                self.assertNotContains(today,'Загрузить Excel')
                self.assertEqual(self.client.get(self.url('today'),{**query,'export':'xlsx'}).status_code,200)
                self.assertTrue(all(str(self.run.pk) in i['url'] for i in today.context['navigation']))

    def test_version_threshold_is_used_and_demo_formula_is_not(self):
        self.run.configuration={**self.run.configuration,'payout_threshold':'.9'};self.run.save()
        response=self.client.get(self.url('today'),{'author':'Иванов','type':'Политики','period':'5'})
        self.assertTrue(response.context['today_goals'])
        self.assertEqual({r['threshold'] for r in response.context['today_goals']},{D('.9')})
        self.assertNotContains(response,'Оба плана ≥ 80%')
        self.assertNotContains(response,'Период кабинета')
        self.assertNotContains(response,'name="period"')
        self.assertEqual(response.context['query'].getlist('period'),[])
        self.assertNotIn('today_period_buttons',response.context)

    def test_old_period_parameters_do_not_limit_current_snapshot(self):
        query={'author':'Иванов','type':'Политики','subdivision':'Д-Москва','currency':'USD'}
        expected=self.client.get(self.url('today'),query)
        for periods in (['1'],['5'],['invalid']):
            response=self.client.get(self.url('today'),{**query,'period':periods})
            self.assertEqual(response.status_code,200)
            self.assertEqual(response.context['ledger']['rows'],expected.context['ledger']['rows'])
            self.assertNotContains(response,'name="period"')
        self.assertContains(self.client.get(self.url('team'),query),'name="period"')

    def test_type_plan_card_uses_complete_coefficient_basis(self):
        response=self.client.get(self.url('today'),{'author':'Иванов','type':'Политики','subdivision':'Д-Москва','currency':'USD'})
        ledger=response.context['ledger']
        source=ledger['sections'][0]['data']['coefficient_performance']
        expected=max((m for m in source if m['period']!='Итого'),key=lambda m:period_code(m['period']))
        actual=response.context['today_department'][0]
        for field in ('plan','fact','ratio'):self.assertEqual(actual[field],expected[field])
        self.assertContains(response,'План вида · Политики · Д-Москва')
        self.assertNotContains(response,'Подразделение · Д-Москва · Политики')

    def test_multiple_authors_require_selection_instead_of_mixed_personal_metrics(self):
        chunk=self.run.chunks.get(dataset='report_pol')
        chunk.payload += [{**r,'АвторСделки':'Другой'} for r in chunk.payload];chunk.save()
        response=self.client.get(self.url('today'))
        self.assertEqual(response.status_code,200)
        self.assertTrue(response.context['needs_author'])
        self.assertNotIn('ledger',response.context)
        self.assertContains(response,'Выберите одного сотрудника')

    def test_uncompleted_snapshot_is_not_published(self):
        self.run.state='running';self.run.save()
        response=self.client.get(self.url('today'))
        self.assertContains(response,'Расчёт выполняется')
        self.assertNotIn('ledger',response.context)


class TodayReportAccessTests(TestCase):
    setUp=access_fixtures.ShareholderRoleAccessTests.setUp
    login_role=access_fixtures.ShareholderRoleAccessTests.login_role
    url=access_fixtures.ShareholderRoleAccessTests.url

    def test_own_person_only_and_tampered_parameters_denied(self):
        self.login_role(POLITICIAN)
        response=self.client.get(self.url('today'),{'period':'1'})
        self.assertEqual(response.status_code,200)
        self.assertEqual({r['author'] for r in response.context['ledger']['rows']},{access_fixtures.OWN})
        self.assertNotContains(response,access_fixtures.OTHER)
        for query in ({'author':access_fixtures.OTHER},{'subdivision':'B'},{'type':'Директора'}):
            self.assertEqual(self.client.get(self.url('today'),query).status_code,403)
            self.assertEqual(self.client.get(self.url('today'),{**query,'export':'xlsx'}).status_code,403)


class TodayProgressTests(SimpleTestCase):
    def test_general_department_values_cannot_replace_coefficient_basis(self):
        from types import SimpleNamespace
        from .services.shareholder_today import enrich
        ledger={'rows':[],'payout_threshold':D('.8'),'sections':[{'kind':'Политики','data':{'coefficient_performance':[{'subdivision':'A','year':2026,'period':'Год','plan':D(150),'fact':D(100),'ratio':D(2)/3}]}}]}
        display={'goals':[],'period_cards':[],'product_sections':[{'kind':'Политики','periods':['Год'],'groups':[{'branch':'A','execution_rows':[{'total_metrics':{'plan':D(200),'fact':D(180),'ratio':D('.9')}}]}]}]}
        context={};enrich(context,ledger,display,QueryDict('author=One'),SimpleNamespace())
        self.assertEqual(context['today_department'][0]['plan'],150)
        self.assertEqual(context['today_department'][0]['fact'],100)
        self.assertEqual(context['today_department'][0]['ratio'],D(2)/3)

    def test_progress_is_bounded_and_missing_values_stay_empty(self):
        self.assertEqual(progress(None),0)
        self.assertEqual(progress(D(-1)),0)
        self.assertEqual(progress(D(2)),100)
        self.assertEqual(progress(D('.9')),75)
