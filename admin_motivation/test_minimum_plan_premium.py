from decimal import Decimal as D
from django.test import SimpleTestCase
from django.template.loader import render_to_string
from .services.plan_premium_forecast import minimum_estimate
from .services.minimum_plan_premium import enrich


class MinimumPlanPremiumTests(SimpleTestCase):
    def row(self,plan,rates):
        return {'СуммаПланUSD':plan,**{f'K{i}':v for i,v in enumerate(rates)}}

    def test_minimum_per_product_not_minimum_of_whole_portfolio(self):
        a=minimum_estimate(self.row(100,[D('.1'),D('.2'),D('.3'),D('.4'),D('.5')]),D('.8'),D('.2'))
        b=minimum_estimate(self.row(200,[D('.3'),D('.4'),D('.5'),D('.6'),D('.7')]),D('.8'),D('.2'))
        self.assertEqual(a['quarter']+b['quarter'],D(56))
        self.assertEqual(a['annual']+b['annual'],D(14))

    def test_zero_missing_invalid_and_currency(self):
        row=self.row(100,[0,1,2,3,4])
        self.assertEqual(minimum_estimate(row,D('.8'),D('.2'))['quarter'],0)
        for v in (None,-1,'NaN'):
            self.assertIsNone(minimum_estimate({**row,'K0':v},D('.8'),D('.2'))['quarter'])
        self.assertEqual(minimum_estimate(self.row(100,[1,2,3,4,5]),D('.8'),D('.2'),D(90))['annual'],D(1800))

    def test_period_summary_does_not_repeat_quarter_premium_in_year(self):
        ledger={'rows':[{'subdivision':'A','author':'B','kind':'Политики','code':c} for c in ('4','5')],
                'minimum_plan_rows':[{'Подразделение':'A','АвторСделки':'B','kind':'Политики','code':c,'quarter':D(80),'annual':D(20)} for c in ('4','5')]}
        display={'period_cards':[{'code':'4'},{'code':'5'}]}
        enrich(display,ledger)
        self.assertEqual([c['minimum_plan'] for c in display['period_cards']],[80,20])
        self.assertEqual(display['minimum_plan'],100)
        ledger['minimum_plan_rows']=[];enrich(display,ledger)
        self.assertIsNone(display['minimum_plan'])

    def test_personal_card_replaces_possible_and_follows_accrued(self):
        card={'code':'4','label':'4 кв.','amount':D(0),'total':D(0),'minimum_plan':D(56),'type_totals':[{'total':D(0)}]}
        html=render_to_string('admin_motivation/reports_next/_my_periods.html',{'single_personal':True,'presentation':{'period_cards':[card]},'ledger':{'currency':'USD'}})
        self.assertNotIn('Возможная премия',html)
        self.assertLess(html.index('Начислено до распределения'),html.index('Мин. премия при 100% плана'))
        self.assertIn('56,00',html)
