from unittest.mock import patch
from django.test import TestCase
from django.urls import reverse
from . import test_shareholders as base, test_coefficient_report_store as coefficients, test_shareholder_deals as deals
from .services import report_metrics,report_read_models


class CheckTests(TestCase):
    setUp=base.SnapshotTests.setUp

    def check_step(self,step):
        return self.client.post(reverse('motivation_report_check',args=[self.run.pk]),{'step':step})

    def test_inventory_and_report_queries_are_distinct(self):
        report_read_models.rebuild(self.run)
        info=self.check_step('inventory').json()
        self.assertTrue(info['indexed'])
        self.assertEqual(info['tables']['Premium']['rows'],2)
        with patch.object(report_metrics,'active',return_value=True):
            for step in ('team','today','mine','registry','detail','executive'):
                result=self.check_step(step).json()
                self.assertIn('Premium',result.get('used',[]),(step,result))
                self.assertIn('Premium',result['summed'])
                self.assertFalse(result['archive'])
                self.assertNotIn('Иванов',str(result))

    def test_no_sample_is_not_proof(self):
        self.assertIn('error',self.check_step('team').json())
        self.run.is_archived=True
        self.run.save()
        self.assertEqual(self.check_step('inventory').status_code,409)

    def test_only_admin(self):
        self.assertContains(self.client.get(reverse('motivation_reports')), 'Проверить таблицы')
        self.assertNotContains(self.client.get(reverse('motivation_reports'),{'year':'2027'}),'Проверить таблицы')
        from django.contrib.auth.models import User
        self.client.force_login(User.objects.create_user(username='other'))
        self.assertEqual(self.check_step('inventory').status_code,403)


class CoefficientChecks(TestCase):
    setUp=coefficients.CoefficientStoreTests.setUp
    prepare=coefficients.CoefficientStoreTests.prepare
    check_step=CheckTests.check_step

    def test_coefficients(self):
        self.prepare()
        for step,table in [('coefficients','CoefficientSummary'),('position','CoefficientDetail')]:
            result=self.check_step(step).json()
            self.assertIn(table,result.get('used',[]),result)


class DealChecks(TestCase):
    setUp=deals.ClosedDealsTests.setUp
    save=deals.ClosedDealsTests.save
    check_step=CheckTests.check_step

    def test_deals(self):
        report_read_models.rebuild(self.run)
        with patch.object(report_metrics,'active',return_value=True):
            result=self.check_step('deals').json()
        self.assertIn('Deal',result.get('summed',[]),result)


class PartnerCheck(TestCase):
    setUp=base.SnapshotTests.setUp
    check_step=CheckTests.check_step

    def test_partner(self):
        from .test_personal_partner_premiums import PersonalPartnerTests
        PersonalPartnerTests.prepare(self)
        report_read_models.rebuild(self.run)
        result=self.check_step('partners').json()
        self.assertIn('Partner',result.get('used',[]),result)


class ForecastCheck(TestCase):
    setUp=coefficients.CoefficientStoreTests.setUp
    check_step=CheckTests.check_step

    def test_forecast(self):
        report_read_models.rebuild(self.run)
        with patch.object(report_metrics,'active',return_value=True):
            result=self.check_step('team').json()
        self.assertIn('Forecast',result.get('summed',[]),result)
