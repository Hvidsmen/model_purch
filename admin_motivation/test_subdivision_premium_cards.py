from copy import deepcopy
from decimal import Decimal as D
from django.test import SimpleTestCase
from django.template.loader import render_to_string
from .test_shareholder_team_columns import data
from .services.reports_next_presenter import present
from .services.subdivision_premium_cards import cards


class SubdivisionPremiumCardsTests(SimpleTestCase):
    def test_all_kinds_sum_per_branch_period_without_double_counting_accrual(self):
        ledger=data(('2','5'))
        second=deepcopy(ledger['rows']);forecast=deepcopy(ledger['plan_forecast_rows'])
        for row in second:row['kind']='Продажи'
        for row in forecast:row['kind']='Продажи'
        ledger['rows']+=second;ledger['plan_forecast_rows']+=forecast;ledger['kinds'].append('Продажи')
        saved=deepcopy(ledger)
        display=present('registry',ledger,ledger,['2','5'])
        groups=cards(ledger,display,['2','5']);quarter,year=groups[0]['cells']
        self.assertEqual(quarter['amount'],D(20))
        self.assertEqual(quarter['possible'],D(40))
        self.assertEqual(quarter['annual_accrual'],D(2))
        self.assertEqual(quarter['forecast_quarter'],D(200))
        self.assertEqual(quarter['forecast_annual'],D(50))
        self.assertEqual(year['amount'],D(40))
        self.assertEqual(year['bonus'],D(10))
        self.assertEqual(year['potential_bonus'],D(14))
        self.assertEqual(year['total'],D(50))
        self.assertEqual(year['forecast_annual'],D(100))
        self.assertEqual(ledger,saved)

    def test_selected_period_only_and_unknown_forecast_stays_unknown(self):
        ledger=data(('3',),unknown=True);display=present('registry',ledger,ledger,['3'])
        groups=cards(ledger,display,['3'])
        self.assertEqual([c['code'] for c in groups[0]['cells']],['3'])
        self.assertIsNone(groups[0]['cells'][0]['forecast_quarter'])
        html=render_to_string('admin_motivation/reports_next/_subdivision_premium_cards.html',dict(subdivision_premiums=groups,presentation=display,ledger=ledger))
        self.assertNotIn('Возможная доплата',html)
        self.assertIn('В годовую премию',html)
        self.assertIn('Премии всего подразделения',html)

    def test_branches_stay_separate(self):
        ledger=data(('1',));other=deepcopy(ledger['rows'][0]);other['subdivision']='B';other['amount']=D(99);ledger['rows'].append(other)
        display=present('registry',ledger,ledger,['1'])
        groups=cards(ledger,display,['1'])
        self.assertEqual([(g['subdivision'],g['cells'][0]['amount']) for g in groups],[('A',D(10)),('B',D(99))])

    def test_both_card_groups_use_agreed_fields_and_minimum_from_saved_plans(self):
        from .services.shareholder_reports import macro_rows
        from .services.subdivision_premium_cards import enrich_kind_minimums
        ledger=data(('2','5'))
        extra=deepcopy(ledger['rows'])
        for row in extra:row['kind']='Продажи'
        ledger['rows']+=extra
        ledger['minimum_plan_rows']=[dict(Подразделение='A',АвторСделки='Person',kind=kind,code=code,quarter=quarter,annual=annual)
            for kind,quarter,annual in [('Политики',D(80),D(40)),('Продажи',D(120),D(60))] for code in ('2','5')]
        display=present('registry',ledger,ledger,['2','5'])
        subdivisions=cards(ledger,display,['2','5'])
        groups=macro_rows(ledger,['2','5']);enrich_kind_minimums(groups,ledger)
        self.assertEqual([c['minimum_plan'] for c in subdivisions[0]['cells']],[D(200),D(100)])
        self.assertEqual([c['minimum_plan'] for c in groups[0]['cells']],[D(80),D(40)])
        for group in [*subdivisions,*groups]:
            for cell in group['cells']:
                html=render_to_string('admin_motivation/reports_next/_overview_premium_period.html',dict(cell=cell,ledger=ledger,presentation=display))
                self.assertIn('Начислено до распределения',html)
                self.assertIn('Мин. премия при 100% плана',html)
                self.assertIn('+ к годовой при вып. плана',html)
                self.assertNotIn('Возможная',html)
                self.assertNotIn('Прогноз при 100%',html)
                if cell['code']=='5':
                    self.assertIn('Доплата к выплате',html)
                    self.assertEqual(cell['total'],cell['amount']+cell['bonus'])
                else:self.assertIn('В годовую премию',html)

    def test_unknown_minimum_is_not_replaced_by_actual_or_possible_premium(self):
        from .services.shareholder_reports import macro_rows
        from .services.subdivision_premium_cards import enrich_kind_minimums
        ledger=data(('2',));display=present('registry',ledger,ledger,['2'])
        self.assertIsNone(cards(ledger,display,['2'])[0]['cells'][0]['minimum_plan'])
        groups=macro_rows(ledger,['2']);enrich_kind_minimums(groups,ledger)
        self.assertIsNone(groups[0]['cells'][0]['minimum_plan'])
