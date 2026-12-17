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

    def test_personal_card_replaces_possible_and_precedes_accrued(self):
        card={'code':'4','label':'4 кв.','amount':D(0),'total':D(0),'minimum_plan':D(56),'type_totals':[{'total':D(0)}]}
        html=render_to_string('admin_motivation/reports_next/_my_periods.html',{'single_personal':True,'presentation':{'period_cards':[card]},'ledger':{'currency':'USD'}})
        self.assertNotIn('Возможная премия',html)
        self.assertLess(html.index('Мин. премия при <em>100% плана</em>'),html.index('Начислено до распределения'))
        self.assertIn('56,00',html)

    def test_authorless_policy_actuals_without_plan_do_not_poison_assigned_plan_total(self):
        from copy import deepcopy
        base=dict(subdivision='A',kind='Политики')
        rows=[dict(base,author=author,code=code,total=D(10)) for author in ('B','—') for code in ('4','5')]
        ledger={'original_rules':True,'rows':rows,'minimum_plan_rows':[
            dict(Подразделение='A',АвторСделки='B',kind='Политики',code=code,quarter=D(80),annual=D(20)) for code in ('4','5')]}
        before=deepcopy(rows)
        display={'period_cards':[{'code':'4'},{'code':'5'}],'type_totals':[{'kind':'Политики'}],
                 'employees':[{'rows':rows[:2]},{'rows':rows[2:]}]}
        enrich(display,ledger)
        self.assertEqual(display['minimum_plan'],100)
        self.assertEqual(display['type_totals'][0]['minimum_plan'],100)
        self.assertIsNone(display['employees'][1]['minimum_plan'])
        self.assertEqual(ledger['rows'],before)
        # A missing named employee or an explicitly unknown saved plan is real unknown data.
        ledger['rows'].append(dict(base,author='Missing',code='4'))
        enrich(display,ledger);self.assertIsNone(display['minimum_plan'])
        ledger['rows'].pop()
        ledger['minimum_plan_rows'].append(dict(Подразделение='A',АвторСделки=None,kind='Политики',code='4',quarter=None,annual=None))
        enrich(display,ledger);self.assertIsNone(display['minimum_plan'])
