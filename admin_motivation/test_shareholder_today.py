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

    def test_year_tile_uses_all_quarter_contributions_and_shows_catchup(self):
        from .models import ShareholderSnapshot
        ShareholderSnapshot.objects.update_or_create(calculation=self.run,mode='combined',dataset='annual_pol',sequence=0,defaults={'payload':[
            {'Подразделение':'Д-Москва','АвторСделки':'Иванов','Год':2026,'Квартал':q,'AnnualUSD':q*10,'AnnualRUB':q*100}
            for q in range(1,5)]})
        response=self.client.get(self.url('today'),{'author':'Иванов','type':'Политики','subdivision':'Д-Москва','period':'5','currency':'RUB'})
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.context['presentation']['annual_accrual'],D(1000))
        self.assertEqual(response.context['presentation']['cumulative']['annual_accrual'],D(1000))
        mixed=self.client.get(self.url('today'),{'author':'Иванов','type':'Политики','subdivision':'Д-Москва','period':['4','5'],'currency':'RUB'})
        self.assertEqual({tab['code'] for tab in mixed.context['today_periods']['tabs'] if tab['active']},{'4','5'})
        for field in ('annual_accrual','potential_bonus'):
            self.assertEqual(mixed.context['presentation'][field],response.context['presentation'][field])
        self.assertContains(response,'+ к годовой премии')
        self.assertNotContains(response,'Доплата к выплате')

    def test_cumulative_card_includes_previous_quarters_without_changing_selected_card(self):
        from .models import ShareholderSnapshot
        chunk=self.run.chunks.get(dataset='report_pol')
        first=[r for r in chunk.payload if period_code(r['КварталМотивации'])=='1']
        chunk.payload.extend(dict(row,КварталМотивации='2 Квартал(1-2 кв)') for row in first)
        chunk.save()
        query={'author':'Иванов','type':'Политики','subdivision':'Д-Москва','currency':'USD'}
        for code in ('2','3','5'):
            page=self.client.get(self.url('today'),{**query,'period':code})
            reference=self.client.get(self.url('mine'),{**query,'period':[str(i) for i in range(1,int(code)+1)]})
            display=page.context['presentation']
            self.assertEqual(display['cumulative']['total'],reference.context['presentation']['total'])
            self.assertTrue({card['code'] for card in display['period_cards']} <= {code})
            self.assertEqual(display['cumulative']['label'],'Итого за год' if code=='5' else 'Итого за ('+', '.join(str(i) for i in range(1,int(code)+1))+' кв.)')
            self.assertContains(page,display['cumulative']['label'])

    def test_saved_money_matches_personal_report_both_currencies_without_live_sql(self):
        with patch('admin_motivation.conns.connect_database',side_effect=AssertionError('Live SQL forbidden')):
            for currency in ('USD','RUB'):
                query={'author':'Иванов','type':'Политики','subdivision':'Д-Москва','period':['1','5'],'currency':currency}
                today=self.client.get(self.url('today'),query)
                mine=self.client.get(self.url('mine'),query)
                self.assertEqual(today.status_code,200)
                self.assertEqual(today.context['presentation']['total'],mine.context['presentation']['total'])
                self.assertContains(today,'На сегодня')
                self.assertNotContains(today,'data-today-tab=')
                self.assertNotContains(today,'id="today-forecast"')
                self.assertNotContains(today,'nr-personal-horizontal')
                self.assertContains(today,'shareholder_today.css?v=lifetime-breakdown-v1')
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
        for goal in response.context['today_goals']:
            self.assertEqual(goal['plan_80'], goal['plan'] * D('.8'))
            self.assertEqual(goal['threshold_amount'], goal['plan'] * D('.9'))
        self.assertNotContains(response,'Оба плана ≥ 80%')
        self.assertNotContains(response,'Период кабинета')
        self.assertNotContains(response,'name="period"')
        self.assertEqual(response.context['query'].getlist('period'),['5'])
        self.assertNotIn('today_period_buttons',response.context)

    def test_first_quarter_plan_reference_is_in_usd_without_a_payout_gate(self):
        from .services import shareholder_regions
        self.run.configuration['regional_rule'] = shareholder_regions.RULE
        self.run.save(update_fields=['configuration'])
        chunk = self.run.chunks.get(dataset='report_pol')
        for row in chunk.payload:
            row.update(Подразделение='Д-Питер', СуммаПланUSDКвартал='123456.78',
                       СуммаОтгрузокUSDКвартал='111222.33')
        chunk.save()
        response = self.client.get(self.url('today'), {
            'author': 'Иванов', 'type': 'Политики', 'currency': 'RUB', 'period': '1',
        })
        goal, = response.context['today_goals']
        self.assertTrue(goal['personal_plan'])
        self.assertIsNone(goal['threshold_amount'])
        self.assertIsNone(goal['threshold_remaining'])
        self.assertContains(response, 'I квартал — без проверки порога')
        self.assertContains(response, """
            <div class="today-plan-values" data-plan-reference>
              <span>План <b>123&nbsp;456,78 USD</b></span>
              <span>80% плана <b>98&nbsp;765,42 USD</b></span>
              <span>Факт <b>111&nbsp;222,33 USD</b></span>
            </div>
        """, html=True)

    def test_period_switches_filter_money_plans_and_preserve_snapshot_and_filters(self):
        from urllib.parse import urlsplit,parse_qs
        query={'author':'Иванов','type':'Политики','subdivision':'Д-Москва','currency':'USD'}
        chunk=self.run.chunks.get(dataset='report_pol')
        first=[r for r in chunk.payload if period_code(r['КварталМотивации'])=='1']
        for label in ('2 Квартал(1-2 кв)','3 Квартал','4 Квартал(1-4 кв)'):
            chunk.payload.extend(dict(row,КварталМотивации=label) for row in first)
        chunk.save()
        with patch('admin_motivation.conns.connect_database',side_effect=AssertionError('Live SQL forbidden')):
            for code in ('1','2','3','4','5'):
                response=self.client.get(self.url('today'),{**query,'period':code})
                self.assertEqual(response.status_code,200)
                self.assertEqual({r['code'] for r in response.context['ledger']['rows']},{code})
                self.assertEqual(response.context['query'].getlist('period'),[code])
                self.assertEqual(response.context['run'].as_of,self.run.as_of)
                mine=self.client.get(self.url('mine'),{**query,'period':code})
                self.assertEqual(response.context['presentation']['total'],mine.context['presentation']['total'])
                self.assertTrue(all(period_code(g['period'])==code for g in response.context['today_department']))
                tabs=response.context['today_periods']['tabs']
                self.assertEqual([t['code'] for t in tabs if t['active']],[code])
                self.assertEqual(len(tabs),5)
                for tab in tabs:
                    params=parse_qs(urlsplit(tab['url']).query)
                    self.assertEqual(params['author'],['Иванов'])
                    self.assertEqual(params['currency'],['USD'])
                    expected = [tab['code']] if '5' in (code, tab['code']) else sorted({code, tab['code']})
                    self.assertEqual(params['period'], expected)
                self.assertContains(response,'data-premium-period="4"')
            response=self.client.get(self.url('today'),query)
            self.assertEqual(response.context['query'].getlist('period'),['4'])
            self.assertNotContains(response,'data-premium-period="all"')
            self.assertEqual(self.client.get(self.url('today'),{**query,'period':'invalid'}).status_code,400)

    def test_plan_details_separate_department_and_person(self):
        chunk=self.run.chunks.get(dataset='report_pol')
        chunk.payload.append(dict(chunk.payload[0],АвторСделки='Другой',СуммаОтгрузокUSDКвартал=400))
        chunk.save()
        response=self.client.get(self.url('today'),{'author':'Иванов','type':'Политики','period':'1','currency':'RUB'})
        item,=response.context['today_plan_details']
        self.assertEqual(item['department']['ratio'],D('.6'))
        self.assertEqual(item['employee']['ratio'],D('.8'))
        self.assertEqual(item['employee']['remaining'],200)
        self.assertEqual(item['families'][0]['plan'],1000)
        self.assertEqual(item['families'][0]['fact'],800)

    def test_selected_quarters_keep_separate_plan_windows(self):
        chunk = self.run.chunks.get(dataset='report_pol')
        first = [r for r in chunk.payload if period_code(r['КварталМотивации']) == '1']
        for label, fact in [('2 Квартал(1-2 кв)', 500), ('3 Квартал', 600), ('4 Квартал(1-4 кв)', 700)]:
            chunk.payload.extend(dict(row, КварталМотивации=label, СуммаОтгрузокUSDКвартал=fact) for row in first)
        chunk.save()
        query = {'author':'Иванов', 'type':'Политики', 'currency':'RUB'}
        for codes in (['3','4'], ['2','3']):
            page = self.client.get(self.url('today'), {**query, 'period': codes})
            details = page.context['today_plan_details']
            self.assertEqual([period_code(d['period']) for d in details], codes)
            self.assertEqual([period_code(g['period']) for g in page.context['today_goals']], codes)
            self.assertEqual(len(page.context['today_plan_periods']), 2)
            self.assertEqual(details[codes.index('3')]['employee']['fact'], 600)
            for code, detail in zip(codes, details):
                single = self.client.get(self.url('today'), {**query, 'period':code})
                self.assertEqual([detail], single.context['today_plan_details'])

    def test_type_plan_card_uses_complete_coefficient_basis(self):
        response=self.client.get(self.url('today'),{'author':'Иванов','type':'Политики','subdivision':'Д-Москва','currency':'USD','period':'5'})
        ledger=response.context['ledger']
        source=ledger['sections'][0]['data']['coefficient_performance']
        expected=max((m for m in source if m['period']!='Итого'),key=lambda m:period_code(m['period']))
        actual=response.context['today_department'][0]
        for field in ('plan','fact','ratio'):self.assertEqual(actual[field],expected[field])
        self.assertContains(response,'<span>Политики · Д-Москва</span>',html=True)
        self.assertNotContains(response,'План вида ·')
        self.assertNotContains(response,'Последняя выбранная цель по каждому виду и подразделению')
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
    def test_annual_families_use_quarters_once_and_cap_remaining(self):
        from .services.shareholder_today import employee_plans
        rows=[dict(Подразделение='A',Год=2026,КварталМотивации=str(q)+' квартал',
                   ГруппаПлановПродаж=name,СуммаПланUSDКвартал=100,СуммаОтгрузокUSDКвартал=110)
              for q,name in enumerate(('1. RAC','2. VRF','3. PROF','Другие'),1)]
        rows.extend([rows[0],dict(rows[0],КварталМотивации='Год')])
        item=employee_plans(rows,'5',True)['A','2026']
        self.assertEqual(item['employee']['plan'],400)
        self.assertEqual(item['employee']['remaining'],0)
        self.assertEqual([row['ratio'] for row in item['families']],[D('1.1')]*4)

    def test_general_department_values_cannot_replace_coefficient_basis(self):
        from types import SimpleNamespace
        from .services.shareholder_today import enrich
        ledger={'rows':[],'payout_threshold':D('.8'),'sections':[{'kind':'Политики','data':{'coefficient_performance':[{'subdivision':'A','year':2026,'period':'Год','plan':D(150),'fact':D(100),'ratio':D(2)/3}]}}]}
        display={'goals':[],'period_cards':[],'product_sections':[{'kind':'Политики','periods':['Год'],'groups':[{'branch':'A','execution_rows':[{'total_metrics':{'plan':D(200),'fact':D(180),'ratio':D('.9')}}]}]}]}
        context={};enrich(context,ledger,display,QueryDict('author=One'),SimpleNamespace())
        self.assertEqual(context['today_department'][0]['plan'],150)
        self.assertEqual(context['today_department'][0]['fact'],100)
        self.assertEqual(context['today_department'][0]['ratio'],D(2)/3)

    def test_plan_highlight_uses_reference_in_first_quarter_and_threshold_afterwards(self):
        from types import SimpleNamespace
        from django.template.loader import render_to_string
        from .services.shareholder_today import enrich
        for period,ratio,threshold,low in [
            ('3 квартал',D('.6337'),D('.8'),True),
            ('3 квартал',D('.85'),D('.9'),True),
            ('3 квартал',D('.8'),D('.8'),False),
            ('1 квартал',D('.7103'),D('.8'),True),
            ('1 квартал',D('.7999'),D('.7'),True),
            ('1 квартал',D('.8'),D('.9'),False),
            ('1 квартал',D('.9072'),D('.8'),False),
            ('1 квартал',D('0'),None,True),
            ('1 квартал',None,D('.8'),False),
            ('Год',None,D('.8'),False),
            ('Год',D('.5'),None,False),
        ]:
            with self.subTest(period=period,ratio=ratio,threshold=threshold):
                metric=dict(subdivision='A',year=2026,period=period,ratio=ratio)
                ledger=dict(rows=[],payout_threshold=threshold,sections=[
                    dict(kind='Политики',data=dict(coefficient_performance=[metric]))])
                context={"presentation":{"total":D(0),"possible":D(0)},"ledger":ledger}
                goal = dict(period=period, kind='Политики', personal_plan=True, plan=D(100),
                            ratio=ratio, threshold=threshold, first_quarter=period_code(period)=='1')
                enrich(context,ledger,{'goals':[goal],'period_cards':[]},QueryDict('author=One'),SimpleNamespace())
                html=render_to_string('admin_motivation/reports_next/_shareholder_today.html',context)
                self.assertIn('<span>Личный план</span>',html)
                self.assertIn('<span>Политики · A</span>',html)
                self.assertEqual(html.count('class="today-plan today-low"'), 2 if low else 0)
                if goal['first_quarter']:
                    self.assertFalse(context['today_goals'][0]['under_threshold'])
                    self.assertFalse(context['today_department'][0]['under_threshold'])
                    self.assertIsNone(context['today_goals'][0]['threshold_amount'])
                    self.assertNotIn('До порога', html)

    def test_progress_is_bounded_and_missing_values_stay_empty(self):
        self.assertEqual(progress(None),0)
        self.assertEqual(progress(D(-1)),0)
        self.assertEqual(progress(D(2)),100)
        self.assertEqual(progress(D('.9')),75)


class TodayMinimumTests(TestCase):
    setUp = fixtures.SnapshotTests.setUp
    url = fixtures.SnapshotTests.url

    def test_goal_matches_period_detail_and_uses_configured_share(self):
        from .models import ShareholderSnapshot
        from .test_plan_premium_forecast import plan, VERSION
        self.run.metadata['plan_forecast_version'] = VERSION
        self.run.configuration.update(quarter_share='75', year_share='25', forecast_usd_rub='90')
        self.run.save()
        ShareholderSnapshot.objects.update_or_create(calculation=self.run, mode='combined',
            dataset='forecast_plan_pol', sequence=0, defaults={'payload':[
                plan(Подразделение='Д-Москва', АвторСделки='Иванов'),
                plan(Подразделение='Д-Москва', АвторСделки='Иванов', Квартал=2, СуммаПланUSD='3000')]})
        for periods, label, amount in [(['1'], 'Квартальная часть · 75%', '7,50'),
                                       (['1','5'], 'Годовая часть · 25%', '10,00')]:
            page = self.client.get(self.url('today'), {'author':'Иванов', 'type':'Политики',
                'subdivision':'Д-Москва', 'period':periods, 'currency':'USD'})
            goals = {period_code(g['period']): g for g in page.context['today_goals']}
            self.assertEqual(set(goals), set(periods))
            for code in periods:
                card = next(c for c in page.context['presentation']['period_cards'] if c['code'] == code)
                self.assertEqual(goals[code]['period_minimum'], card['minimum_plan'])
            self.assertContains(page, label, count=1)
            self.assertContains(page, '<b>'+amount+' USD</b>')
