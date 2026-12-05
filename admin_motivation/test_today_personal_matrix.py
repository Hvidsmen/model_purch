from decimal import Decimal as D
from django.test import TestCase,SimpleTestCase
from django.template.loader import render_to_string
from . import test_personal_matrix_premiums as fixtures
from .services.personal_matrix_premiums import enrich


class TodayMatrixTests(TestCase):
    setUp=fixtures.PersonalMatrixPremiumTests.setUp
    prepare=fixtures.PersonalMatrixPremiumTests.prepare
    url=fixtures.PersonalMatrixPremiumTests.url

    def test_today_uses_same_matrix_columns_values_and_conditions_as_mine(self):
        self.prepare()
        for currency in ('USD','RUB'):
            query=dict(author='Иванов',type='Политики',subdivision='Д-Москва',currency=currency,period=['1','2','3','4','5'])
            today=self.client.get(self.url('today'),{**query,'today_section':'products'})
            mine=self.client.get(self.url('mine'),{**query,'period':['1','2','3','4','5']})
            self.assertEqual(today.status_code,200)
            left=today.context['presentation'];right=mine.context['presentation']
            for a,b in zip(left['product_sections'],right['product_sections']):
                self.assertEqual(a['premium_columns'],b['premium_columns'])
                for ga,gb in zip(a['groups'],b['groups']):
                    self.assertEqual(ga['premium_summary'],gb['premium_summary'])
                    self.assertEqual(ga['premium_periods'],gb['premium_periods'])
            self.assertContains(today,'data-premium-schema')
            html=render_to_string('admin_motivation/reports_next/_personal_product_matrix.html',{'presentation':left,'ledger':today.context['ledger'],'show_matrix_kind':True})
            self.assertIn('Мин. премия при 100% плана',html)
            self.assertNotIn('Возможная премия',html)
            self.assertNotIn('Показывать остаток',html)


class MatrixKindConditionTests(SimpleTestCase):
    def test_paid_other_kind_does_not_hide_policy_potential(self):
        display={'period_cards':[{'code':'3','total':D(100)}],
            'product_sections':[{'kind':kind,'periods':['3 Квартал'],'groups':[]} for kind in ('Политики','Продажи')]}
        ledger={'currency':'USD','original_rules':True,'sections':[{'kind':kind,'data':{}} for kind in ('Политики','Продажи')],'rows':[{'kind':'Политики','code':'3','total':D(0)},{'kind':'Продажи','code':'3','total':D(100)}]}
        enrich(display,ledger)
        fields=[dict(section['premium_columns'][0]['fields']) for section in display['product_sections']]
        self.assertIn('potential',fields[0]);self.assertNotIn('potential',fields[1])
