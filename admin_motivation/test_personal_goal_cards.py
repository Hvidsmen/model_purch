from copy import deepcopy
from decimal import Decimal as D
from django.test import SimpleTestCase
from django.template.loader import render_to_string
from .services.personal_goal_cards import combined


class PersonalGoalCardTests(SimpleTestCase):
    def goals(self):
        common=dict(kind='Политики',branch='Д-Питер',plan=D(100),fact=D(43),ratio=D('.43'),
                    remaining=D(57),threshold=D('.8'),threshold_remaining=D(37),under_threshold=True,
                    progress=43,personal_plan=True)
        return [{**common,'period':'3 квартал'},{**common,'period':'4 квартал','calculated':D(10)},
                {**common,'period':'Год','calculated':D(20)},
                {**common,'period':'Итого за выбранные периоды','is_total':True}]

    def test_equal_goals_combine_without_summing_or_mutating_source(self):
        goals=self.goals();saved=deepcopy(goals)
        cards=combined(goals)
        self.assertEqual([g['period'] for g in cards],['3 квартал','IV квартал и год','Итого за выбранные периоды'])
        self.assertEqual(cards[1]['plan'],100)
        self.assertEqual(cards[1]['remaining'],57)
        self.assertEqual(goals,saved)
        html=render_to_string('admin_motivation/reports_next/_my_goals.html',
            {'presentation':{'goals_with_total':goals},'shareholder_report':True,'combine_personal_explanations':True})
        self.assertEqual(html.count('IV квартал и год'),1)
        self.assertNotIn('Годовая цель',html)
        self.assertIn('--nr-period-card-count:4',html)
        self.assertIn('nr-goal-combined',html)
        self.assertEqual(cards[1]['column_span'],2)

    def test_different_plan_fact_gate_branch_or_kind_do_not_combine(self):
        for field,value in [('plan',D(120)),('fact',D(44)),('threshold',D('.9')),('branch','Д-Ростов'),
                            ('kind','Продажи'),('personal_plan',False),('reward_at_target',D(500))]:
            goals=self.goals();goals[2][field]=value
            with self.subTest(field=field):self.assertEqual(len(combined(goals)),4)

    def test_one_period_unknown_bases_and_duplicate_targets_are_left_intact(self):
        goals=self.goals()
        self.assertEqual(combined(goals[:2]),goals[:2])
        goals[2]['plan']=None
        self.assertEqual(combined(goals),goals)
        goals=self.goals();goals.append(dict(goals[1]))
        self.assertEqual(combined(goals),goals)
        self.assertEqual(combined(None),[])

    def test_different_years_do_not_combine(self):
        goals=self.goals();goals[1]['period']='2026 · 4 квартал';goals[2]['period']='2027 · Год'
        self.assertEqual(len(combined(goals)),4)
