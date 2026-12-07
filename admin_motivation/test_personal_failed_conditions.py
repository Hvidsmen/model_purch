from copy import deepcopy
from decimal import Decimal as D
from django.test import SimpleTestCase,TestCase
from django.template.loader import render_to_string
from . import test_zero_premium_reasons as fixtures
from .services.zero_premium_reasons import Reasons
from .services.personal_period_explanations import failed_conditions


class PersonalFailedConditionsTests(SimpleTestCase):
    def test_only_failed_kind_gate_uses_its_own_dollar_base_not_personal_percent(self):
        raw=[fixtures.source(1,90),fixtures.source(2,96)]
        reasons=Reasons(fixtures.run(),'Политики',raw,[raw[1]],[fixtures.base('86.76')],[fixtures.base('71.56')])
        before=deepcopy(raw)
        reasons.get('Д-Питер','Иванов',2026,'2',D(0))
        conditions=reasons.failures_for('Д-Питер','Иванов',2026,'2')
        self.assertEqual(len(conditions),1)
        self.assertEqual(conditions[0]['label'],'План отдела')
        self.assertEqual(conditions[0]['remaining'],D('8.44'))
        banner=failed_conditions({'rows':[{'failed_conditions':conditions}]})
        html=render_to_string('admin_motivation/reports_next/_personal_failed_conditions.html',{'personal_failed_conditions':banner})
        self.assertIn('8,44',html)
        self.assertIn('USD до порога выплаты',html)
        self.assertNotIn('%',html)
        self.assertNotIn('Политики',html)
        self.assertEqual(raw,before)

    def test_all_failed_gates_have_correct_remaining_amount(self):
        raw=[fixtures.source(1,60),fixtures.source(2,60)];raw[1]['СуммаОтгрузокUSD']=50
        reasons=Reasons(fixtures.run(),'Политики',raw,[raw[1]],[fixtures.base(70)],[fixtures.base(71)])
        reasons.get('Д-Питер','Иванов',2026,'2',D(0))
        conditions=reasons.failures_for('Д-Питер','Иванов',2026,'2')
        self.assertEqual({c['label']:c['remaining'] for c in conditions},
            {'План подразделения':D(10),'План отдела':D(9),'Личный план':D(40),'План по формуле «Группа планов продаж» (RAC)':D(30)})

    def test_passed_gates_q1_and_non_threshold_zero_do_not_produce_banner(self):
        raw=[fixtures.source(1,90),fixtures.source(2,96)]
        for code,paid,possible in [('2',D(40),D(40)),('1',D(0),D(40)),('2',D(0),D(0))]:
            source=deepcopy(raw);source[-1]['СуммаМотивацииUSD']=possible
            reasons=Reasons(fixtures.run(),'Политики',source,[source[-1]],[fixtures.base(90)],[fixtures.base(90)])
            reasons.get('Д-Питер','Иванов',2026,code,paid)
            self.assertEqual(reasons.failures_for('Д-Питер','Иванов',2026,code),[])
        self.assertEqual(render_to_string('admin_motivation/reports_next/_personal_failed_conditions.html',{}).strip(),'')

    def test_same_full_year_gate_shown_once_for_q4_and_year(self):
        common=dict(label='Личный план',remaining=D(10),plan=D(100),fact=D(70),threshold=D('.8'),branch='Д-Питер',kind='Политики',author='Иванов')
        rows=[{'failed_conditions':[{**common,'code':code}]} for code in ('4','5')]
        result=failed_conditions({'rows':rows})
        self.assertEqual(len(result),1)
        self.assertEqual(result[0]['period'],'4 квартал(1-4 кв) и год')
        self.assertEqual(result[0]['remaining'],10)


class PersonalFailureBannerReportTests(TestCase):
    def test_failed_checks_are_inside_goal_cards_and_period_popovers_are_removed(self):
        from .test_shareholder_original_rules import OriginalSnapshotTests,gate
        from .test_shareholder_personal_targets import source_rows
        from .services import shareholder_runner
        from .models import ShareholderSnapshot
        OriginalSnapshotTests.setUp(self)
        self.run.chunks.all().delete()
        self.run.metadata.update(fixtures.run().metadata);self.run.save(update_fields=['metadata'])
        rows=source_rows()
        for row in rows:
            if row['КварталМотивации']=='2 Квартал':row['СуммаМотивацииUSDУчетПроцента']=0
        ShareholderSnapshot.objects.create(calculation=self.run,mode='combined',dataset='report_pol',sequence=0,payload=shareholder_runner.serial(rows))
        ShareholderSnapshot.objects.create(calculation=self.run,mode='combined',dataset='eligibility_pol',sequence=0,payload=[gate(r,False) for r in rows if r['КварталМотивации']=='Год'])
        ShareholderSnapshot.objects.create(calculation=self.run,mode='combined',dataset='dept_pol',sequence=0,payload=[{'Подразделение':'Д-Питер','Год':2026,'КварталМотивации':'2 Квартал','Plan_':100,'Fact_':90}])
        page=self.client.get(OriginalSnapshotTests.url(self,'mine'),{'currency':'USD','period':'2','type':'Политики','subdivision':'Д-Питер','author':'Иванов'})
        self.assertEqual(page.status_code,200)
        self.assertTrue(page.context['personal_failed_conditions'])
        text=page.content.decode()
        self.assertGreater(text.index('Что осталось до выполнения условий выплаты'),text.index('id="my-premium-goals"'))
        import re
        goals=re.findall(r'<article class="nr-period nr-goal[^"]*">(.*?)</article>',text,re.S)
        self.assertTrue(any('Что осталось до выполнения условий выплаты' in goal for goal in goals))
        self.assertNotContains(page,'data-personal-explanation-trigger')
        self.assertNotContains(page,'при требуемых')
        self.assertEqual(page.context['ledger']['total'],0)
        detail=self.client.get(OriginalSnapshotTests.url(self,'detail'),{'currency':'USD','period':'2','type':'Политики','subdivision':'Д-Питер','author':'Иванов'})
        self.assertEqual(detail.status_code,200)
        self.assertTrue(detail.context['personal_failed_conditions'])
        self.assertContains(detail,'Что осталось до выполнения условий выплаты')


class GoalConditionPlacementTests(SimpleTestCase):
    def test_each_condition_is_below_its_own_goal_and_combined_year_once(self):
        import re
        base=dict(kind='Политики',branch='Д-Питер',author='Иванов',plan=D(100),fact=D(50),remaining=D(50))
        goals=[{**base,'period':p} for p in ('1 квартал','2 квартал','3 квартал','4 квартал','Год')]+[{'is_total':True,'period':'Итого'}]
        conditions=[{**base,'codes':['2'],'period':'2 квартал','label':'Условие второго','remaining':D(10)},
                    {**base,'codes':['4','5'],'period':'4 квартал и год','label':'Годовое условие','remaining':D(20)}]
        html=render_to_string('admin_motivation/reports_next/_my_goals.html',dict(presentation={'goals_with_total':goals},personal_failed_conditions=conditions,single_personal=True,shareholder_report=True))
        cards=re.findall(r'<article[^>]*>(.*?)</article>',html,re.S)
        self.assertEqual(len(cards),5)
        self.assertNotIn('Условие второго',cards[0])
        self.assertIn('Условие второго',cards[1])
        self.assertNotIn('Годовое условие',cards[1])
        self.assertNotIn('Что осталось до выполнения условий выплаты',cards[2])
        self.assertIn('Годовое условие',cards[3])
        self.assertEqual(html.count('Годовое условие'),1)
        self.assertNotIn('Что осталось до выполнения условий выплаты',cards[4])


class DetailedConditionPlacementTests(SimpleTestCase):
    def test_detail_card_filters_period_kind_and_branch(self):
        conditions=[dict(code=code,codes=[code],period=code,label=label,remaining=D(10),kind=kind,branch=branch)
                    for code,label,kind,branch in [('2','Нужное условие','Политики','Д-Питер'),('3','Другой период','Политики','Д-Питер'),('2','Другой вид','Продажи','Д-Питер'),('2','Другой филиал','Политики','Д-Ростов')]]
        context=dict(kind='detail',row=dict(kind='Политики',subdivision='Д-Питер',formula='',scope_author=''),target=dict(code='2',remaining=D(20)),personal_failed_conditions=conditions)
        html=render_to_string('admin_motivation/reports_next/_target_card.html',context)
        self.assertIn('Нужное условие',html)
        for label in ('Другой период','Другой вид','Другой филиал'):self.assertNotIn(label,html)
        context['kind']='team'
        self.assertNotIn('Нужное условие',render_to_string('admin_motivation/reports_next/_target_card.html',context))

    def test_personal_conditions_do_not_depend_on_layout_flag(self):
        goal=dict(period='2 квартал',plan=D(100),fact=D(50),remaining=D(50))
        condition=dict(code='2',codes=['2'],period='2 квартал',label='План отдела',remaining=D(10))
        html=render_to_string('admin_motivation/reports_next/_my_goals.html',dict(presentation={'goals_with_total':[goal]},personal_failed_conditions=[condition],combine_personal_explanations=True))
        self.assertIn('Что осталось до выполнения условий выплаты',html)
        self.assertIn('10,00',html)


class PopoverDollarConditionsTests(SimpleTestCase):
    def test_popover_uses_failed_gate_usd_instead_of_percent_or_passed_personal_gate(self):
        from .services.personal_period_explanations import enrich
        display={'period_cards':[{'code':'5','label':'Год','zero_reasons':['Не пройден порог: 65,74% при требуемых 80%.']}],
                 'goals_with_total':[{'period':'Год','threshold_remaining':D(0),'threshold':D('.8'),'personal_plan':True}]}
        condition={'code':'5','label':'План отдела','remaining':D('2213868.11'),'plan':D(100),'fact':D(60)}
        enrich(display,{'rows':[{'failed_conditions':[condition]}]})
        html=render_to_string('admin_motivation/reports_next/_personal_explanation_content.html',{'panel':display['personal_explanations'][0],'presentation':display,'ledger':{'currency':'RUB'}})
        self.assertIn('2 213 868,11',html.replace('\xa0',' '))
        self.assertIn('USD до порога выплаты',html)
        self.assertNotIn('%',html)
        self.assertNotIn('Порог достигнут',html)
