from copy import deepcopy
from decimal import Decimal as D
from django.test import SimpleTestCase
from django.template.loader import render_to_string
from .services.personal_period_explanations import enrich
from .test_shareholder_team_columns import data
from .services.reports_next_presenter import present


class PersonalPeriodExplanationsTests(SimpleTestCase):
    def display(self):
        ledger=data(('1','2','5'));display=present('registry',ledger,ledger,['1','2','5'])
        display['goals_with_total']=[dict(period='1 Квартал',kind='Политики',personal_plan=True,first_quarter=True,ratio=D(1),plan=D(100),fact=D(100)),
            dict(period='2 Квартал(1-2 кв)',kind='Политики',personal_plan=True,ratio=D('.7'),threshold=D('.8'),threshold_remaining=D(10),under_threshold=True,plan=D(100),fact=D(70),remaining=D(30),progress=70),
            dict(period='Год',kind='Политики',personal_plan=True,ratio=D('.6'),threshold=D('.8'),threshold_remaining=D(20),under_threshold=True),
            dict(period='Итого',is_total=True,basis_note='Итог берётся по последнему окну плана.')]
        display['period_cards'][1]['zero_reasons']=['Не пройден порог политиков: 70% при требуемых 80%.']
        display['period_cards'][1]['type_totals'][0]['zero_reasons']=list(display['period_cards'][1]['zero_reasons'])
        display['zero_reasons']=['Нулевой итог.']
        return display,ledger

    def test_one_panel_per_period_deduplicates_reasons_and_does_not_mutate_amounts(self):
        display,ledger=self.display();saved=deepcopy(display)
        enrich(display)
        self.assertEqual([p['code'] for p in display['personal_explanations']],['1','2','5','total'])
        self.assertEqual(display['personal_explanations'][1]['reasons'],['Не пройден порог политиков: 70% при требуемых 80%.'])
        self.assertEqual(len(display['personal_explanations'][1]['goals']),1)
        self.assertEqual({k:v for k,v in display.items() if k!='personal_explanations'},saved)

    def test_combined_mode_keeps_conditions_and_reasons_once_in_premium_popovers(self):
        display,ledger=self.display();enrich(display)
        context=dict(presentation=display,ledger=ledger,shareholder_report=True,shareholder_policy_gate=True,combine_personal_explanations=True)
        goal=render_to_string('admin_motivation/reports_next/_my_goals.html',context)
        premium=render_to_string('admin_motivation/reports_next/_my_periods.html',context)
        explanation=premium
        phrase='Не пройден порог политиков: 70% при требуемых 80%.'
        self.assertNotIn(phrase,goal);self.assertEqual(premium.count(phrase),1)
        self.assertEqual(explanation.count(phrase),1)
        self.assertNotIn('Условия и пояснения',goal)
        self.assertNotIn('Личный план — одна из',goal)
        self.assertIn('Личный план — одна из',explanation)
        self.assertIn('popover="manual"',premium)
        self.assertEqual(premium.count('data-personal-explanation-trigger'),4)
        self.assertNotIn('Пояснения по периодам',premium)
        self.assertIn('Итог берётся по последнему окну плана.',explanation)
        self.assertEqual(explanation.count('data-personal-explanation='),4)
        self.assertIn('USD',premium)

    def test_ordinary_goals_and_premium_cards_keep_existing_explanations(self):
        display,ledger=self.display();context=dict(presentation=display,ledger=ledger)
        goals=render_to_string('admin_motivation/reports_next/_my_goals.html',context)
        premium=render_to_string('admin_motivation/reports_next/_my_periods.html',context)
        self.assertIn('Условия и пояснения',goals)
        self.assertIn('Не пройден порог политиков: 70% при требуемых 80%.',premium)

    def test_multiple_kinds_share_one_period_and_keep_nonzero_parent_type_reasons(self):
        display,ledger=self.display()
        display['goals_with_total'].insert(2,dict(period='2 квартал',kind='Продажи',threshold_remaining=D(0)))
        card=display['period_cards'][1];card['zero_reasons']=[];card['amount']=D(100)
        enrich(display)
        panel=display['personal_explanations'][1]
        self.assertEqual(len(panel['goals']),2)
        self.assertEqual(len(panel['reasons']),1)
        enrich({})  # No empty explanation header/panels.
        html=render_to_string('admin_motivation/reports_next/_personal_period_explanations.html',dict(presentation={}))
        self.assertNotIn('Пояснения по периодам',html)


    def test_single_personal_view_hides_redundant_kind_labels_without_changing_values(self):
        display,ledger=self.display();enrich(display)
        saved=deepcopy(display)
        context=dict(presentation=display,ledger=ledger,single_personal=True,
            shareholder_report=True,combine_personal_explanations=True)
        goals=render_to_string('admin_motivation/reports_next/_my_goals.html',context)
        premium=render_to_string('admin_motivation/reports_next/_my_periods.html',context)
        self.assertNotIn(' · Политики',goals)
        self.assertNotIn('<span>Политики</span>',premium)
        self.assertIn('Начислено до распределения',premium)
        self.assertEqual(display,saved)
        reasons=render_to_string('admin_motivation/reports_next/_zero_premium_reasons.html',
            {'single_personal':True,'reasons':['Политики · Д-Питер · Иванов: порог не выполнен.']})
        self.assertNotIn('Политики · ',reasons)
        self.assertIn('Д-Питер · Иванов: порог не выполнен.',reasons)
        context['single_personal']=False
        self.assertIn(' · Политики',render_to_string('admin_motivation/reports_next/_my_goals.html',context))


    def test_possible_premium_is_replaced_for_personal_accrual(self):
        for paid in (D(100),D(0),D(-10)):
            display,ledger=self.display()
            for card in display['period_cards']:
                card.update(total=paid,amount=paid,type_totals=[{'kind':'Политики','total':paid}])
            display.update(total=paid,type_totals=[{'kind':'Политики','total':paid}])
            context=dict(presentation=display,ledger=ledger,single_personal=True)
            with self.subTest(paid=paid):
                html=render_to_string('admin_motivation/reports_next/_my_periods.html',context)
                self.assertNotIn('Возможная премия',html)
                self.assertEqual(html.count('Мин. премия при <em>100% плана</em>'),len(display['period_cards'])+1)
                self.assertIn('Начислено до распределения',html)
            context['single_personal']=False
            self.assertIn('Возможная премия',render_to_string('admin_motivation/reports_next/_my_periods.html',context))


    def test_potential_year_catchup_caption_is_shown_only_for_zero_personal_accrual(self):
        for paid in (D(100),D(0),D(-10)):
            display,ledger=self.display()
            display['show_catchup']=True
            for card in display['period_cards']:
                card.update(total=paid,amount=paid,potential_bonus=D(25))
            context=dict(presentation=display,ledger=ledger,single_personal=True,shareholder_original_rules=True)
            html=render_to_string('admin_motivation/reports_next/_my_periods.html',context)
            with self.subTest(paid=paid):
                self.assertEqual(html.count('+ к годовой при вып. плана'),len(display['period_cards']) if paid==0 else 0)
                self.assertNotIn('Возможная доплата за кварталы',html)
