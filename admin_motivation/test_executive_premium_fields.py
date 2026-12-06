from django.test import TestCase
from . import test_shareholder_original_rules as fixtures
from .models import ShareholderSnapshot
from .services.plan_premium_forecast import VERSION as PLAN_VERSION
from .services.sql_plan_forecast import VERSION as SQL_VERSION


class ExecutivePremiumFieldsTests(TestCase):
    setUp=fixtures.OriginalSnapshotTests.setUp
    url=fixtures.OriginalSnapshotTests.url

    def test_executive_reads_saved_minimum_in_both_card_groups_and_keeps_payable_total(self):
        self.run.metadata.update(plan_forecast_version=PLAN_VERSION,forecast_materialized_version=SQL_VERSION)
        self.run.configuration['forecast_usd_rub']='90';self.run.save()
        ShareholderSnapshot.objects.create(calculation=self.run,mode='combined',dataset='forecast_plan_pol',sequence=0,payload=[{
            'Подразделение':'Д-Москва','АвторСделки':'Иванов','Год':2026,'Квартал':1,
            'MinimumQuarterUSD':'80','MinimumAnnualUSD':'20','MinimumQuarterRUB':'7200','MinimumAnnualRUB':'1800'}])
        for currency,minimum in [('USD',80),('RUB',7200)]:
            response=self.client.get(self.url('executive'),{'period':'1','type':'Политики','currency':currency})
            self.assertEqual(response.status_code,200)
            self.assertEqual(response.context['subdivision_premiums'][0]['cells'][0]['minimum_plan'],minimum)
            self.assertEqual(response.context['macro_rows'][0]['cells'][0]['minimum_plan'],minimum)
            self.assertEqual(response.context['presentation']['total'],response.context['ledger']['total'])
            self.assertContains(response,'Мин. премия при 100% плана',count=2)
            self.assertContains(response,'Начислено до распределения',count=2)
            self.assertContains(response,'+ к годовой при вып. плана',count=2)
            self.assertNotContains(response,'Возможная премия')
