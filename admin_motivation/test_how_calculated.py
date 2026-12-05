from decimal import Decimal as D
from unittest.mock import patch
from django.test import TestCase
from django.http import QueryDict
from django.urls import reverse
from . import test_plan_premium_forecast as fixtures
from .models import ShareholderSnapshot
from .services import how_calculated as service


class HowCalculatedTests(TestCase):
    setUp=fixtures.PlanForecastSnapshotTests.setUp

    def test_short_guide_uses_saved_shares_and_policy_rules(self):
        url=reverse('motivation_calculation_guide_2026',args=[self.run.pk])
        response=self.client.get(url)
        self.assertContains(response,'Как считается премия · кратко')
        self.assertContains(response,'максимум на 10%')
        self.assertIn('configuration',response.context['run'].get_deferred_fields())
        self.assertContains(response,'Квартальная и годовая доли задаются в настройках расчёта')
        self.run.configuration['regional_gate_version']='policy-personal-formula-v2'
        self.run.save(update_fields=['configuration'])
        self.assertContains(self.client.get(url),'Общий план подразделения для них не является условием')
        self.assertEqual(self.client.post(url).status_code,405)

    def test_explanation_pages_keep_full_report_navigation_and_selected_identity(self):
        from urllib.parse import urlsplit,parse_qs
        query={'subdivision':'A','type':'Политики','author':'One','currency':'USD'}
        for url,extra,active in [(self.url(),{},'Коэффициенты и сегменты'),(self.url(),{'view':'discounts'},'Коэффициенты и сегменты'),(reverse('motivation_calculation_guide_2026',args=[self.run.pk]),{},'Как считается премия · кратко')]:
            response=self.client.get(url,{**query,**extra})
            self.assertEqual(response.status_code,200)
            self.assertContains(response,'aria-label="Отчёты одного расчёта"')
            navigation=response.context['navigation']
            self.assertEqual([item['title'] for item in navigation if item['active']],[active])
            for label in ('На сегодня','Премии команды','Моя премия','Коэффициенты и сегменты','Как считается премия · кратко'):
                item=next(item for item in navigation if item['title']==label)
                params=parse_qs(urlsplit(item['url']).query)
                self.assertEqual(params['author'],['One'])
                self.assertEqual(params['subdivision'],['A'])
                self.assertNotIn('view',params)

    def test_discounts_show_only_approved_thresholds_without_forecast(self):
        from datetime import date
        from .models import GlobalCoeffVersion,DiscountSegment
        from django.db.models import QuerySet
        version=GlobalCoeffVersion(effective_from=date(2025,1,1),status='approved')
        QuerySet.bulk_create(GlobalCoeffVersion.objects.all(),[version])
        QuerySet.bulk_create(DiscountSegment.objects.all(),[DiscountSegment(version=version,type_discount='Тест сегментов',o0=0,o1=10,o2=None,o3=30,o4=40)])
        QuerySet.bulk_create(DiscountSegment.objects.all(),[DiscountSegment(version=version,type_discount='Все пороги пустые'),DiscountSegment(version=version,type_discount='Только ноль',o0=0)])
        draft=GlobalCoeffVersion(effective_from=date(2026,2,1),status='draft')
        QuerySet.bulk_create(GlobalCoeffVersion.objects.all(),[draft])
        QuerySet.bulk_create(DiscountSegment.objects.all(),[DiscountSegment(version=draft,type_discount='Скрытый черновик',o0=99)])
        with patch('admin_motivation.how_calculated_views.how_calculated.report',side_effect=AssertionError('No premium forecast')):
            response=self.client.get(self.url(),{'view':'discounts'})
        self.assertContains(response,'Сегменты скидок')
        self.assertContains(response,'Тест сегментов')
        self.assertNotContains(response,'Скрытый черновик')
        self.assertNotContains(response,'Все пороги пустые')
        self.assertContains(response,'Только ноль')
        self.assertNotContains(response,'Прогноз премии')
        self.assertNotContains(response,'Мин. прогнозируемая премия')
        self.assertEqual(response.context['periods'][0]['start'],date(2026,1,1))
        self.assertContains(response,'>0</td>',html=False)
        self.assertContains(response,'>—</td>',html=False)

    def test_employee_choices_link_branch_kind_and_author(self):
        self.set_plans([fixtures.plan(),fixtures.plan(Подразделение='B',АвторСделки='Other')])
        page=self.client.get(self.url())
        self.assertEqual(page.context['employee_links'],{'A':{'Политики':['One']},'B':{'Политики':['Other']}})
        self.assertEqual(page.context['people'],[])
        chosen=self.client.get(self.url(),{'subdivision':'A','type':'Политики'})
        self.assertEqual(chosen.context['choices']['author'],['One'])

    def test_scoped_plan_cache_avoids_reloading_and_details_are_grouped(self):
        from django.core.cache import cache
        from django.utils import timezone
        cache.clear()
        self.run.completed_at=timezone.now()
        self.run.save(update_fields=['completed_at'])
        self.set_plans([fixtures.plan(СуммаПланUSD=100,ДатаЗакрытияСделки='2026-01-01'),fixtures.plan(СуммаПланUSD=200,ДатаЗакрытияСделки='2026-01-02')])
        query=QueryDict('subdivision=A&type=Политики&author=One&currency=USD')
        result=service.selected_report(self.run,query,['Политики'])
        details=result[0]['positions'][0]['details']
        self.assertEqual(len(details),2) # quarter and annual, two dates each
        self.assertEqual(details[0]['count'],2)
        self.assertEqual(details[0]['plan'],D(300))
        with patch.object(service,'report',side_effect=AssertionError('Cached plan should not reload')):
            self.assertEqual(service.selected_report(self.run,query,['Политики']),result)
        from types import SimpleNamespace
        from .services.shareholder_scope import current
        token=current.set(SimpleNamespace(cache_identity=lambda:'different-permissions'))
        try:
            with patch.object(service,'report',return_value=[]) as build:
                self.assertEqual(service.selected_report(self.run,query,['Политики']),[])
                build.assert_called_once()
        finally:current.reset(token)
        links=service.employee_links(self.run,['Политики'])
        with self.assertNumQueries(0):self.assertEqual(service.employee_links(self.run,['Политики']),links)
        other=QueryDict('subdivision=A&type=Политики&author=Nobody&currency=USD')
        self.assertEqual(service.selected_report(self.run,other,['Политики']),[])
        self.run.configuration['forecast_usd_rub']='100'
        rub=QueryDict('subdivision=A&type=Политики&author=One&currency=RUB')
        self.assertEqual(service.selected_report(self.run,rub,['Политики'])[0]['minimum'],D(300))
        cache.clear()

    def set_plans(self,rows):
        self.run.chunks.filter(dataset='forecast_plan_pol').delete()
        ShareholderSnapshot.objects.create(calculation=self.run,mode='combined',dataset='forecast_plan_pol',sequence=0,payload=rows)

    def url(self):return reverse('motivation_how_calculated',args=[self.run.pk])

    def test_minimum_full_period_uses_each_native_rate_and_never_doubles_year_plan(self):
        self.set_plans([fixtures.plan(СуммаПланUSD=100),fixtures.plan(Квартал=2,СуммаПланUSD=200,K0='.02')])
        result=service.report(self.run,QueryDict('currency=USD'),'coefficients',['Политики'])
        person=result[0]
        self.assertEqual(person['plan'],300)
        self.assertEqual(person['minimum'],D(5))
        self.assertEqual(person['quarter'],D(4));self.assertEqual(person['annual'],D(1))
        self.assertEqual(person['positions'][0]['minimum_rate_low'],D('.01'))
        self.assertEqual(person['positions'][0]['minimum_rate_high'],D('.02'))
        rub=service.report(self.run,QueryDict('currency=RUB'),'coefficients',['Политики'])[0]
        self.assertEqual(rub['minimum'],D(450))

    def test_top_five_breaks_equal_turnover_percent_ties_by_premium_and_excludes_unknown_and_zero(self):
        rows=[fixtures.plan(Марка=str(i),СуммаПланUSD=100*i) for i in range(1,8)]
        rows += [fixtures.plan(Марка='Unknown',K0=None),fixtures.plan(Марка='Zero',K0=0)]
        self.set_plans(rows)
        person=service.report(self.run,QueryDict('currency=USD'),'coefficients',['Политики'])[0]
        self.assertIsNone(person['minimum'])
        ranked=[p for p in person['positions'] if p['rank']]
        self.assertEqual([p['brand'] for p in ranked],['7','6','5','4','3'])
        self.assertEqual([p['rank'] for p in ranked],[1,2,3,4,5])

    def test_discount_distribution_and_forecast_do_not_double_quarter_and_annual(self):
        self.set_plans([fixtures.plan(СуммаПланUSD=100)])
        result=service.report(self.run,QueryDict('currency=USD'),'discounts',['Политики'])[0]
        self.assertEqual(result['forecast'],D('2.5')) # 25% K0 + 75% K2.
        steps=result['positions'][0]['discounts']
        self.assertEqual(sum(r['plan'] for r in steps),100)
        self.assertEqual(sum(r['quarter'] for r in steps),D(2))
        self.assertEqual(sum(r['annual'] for r in steps),D('.5'))
        self.assertEqual(sum(r['total'] for r in steps),result['forecast'])

    def test_coefficients_need_no_history_and_unknown_discounts_remain_unknown(self):
        self.set_plans([fixtures.plan()]);self.run.chunks.filter(dataset='forecast_history').delete()
        with patch('admin_motivation.services.plan_premium_forecast.History',side_effect=AssertionError('No history for minimum')):
            self.assertEqual(service.report(self.run,QueryDict('currency=USD'),'coefficients',['Политики'])[0]['minimum'],D(10))
        discounts=service.report(self.run,QueryDict('currency=USD'),'discounts',['Политики'])[0]
        self.assertIsNone(discounts['forecast'])
        self.assertTrue(all(step['plan'] is None for step in discounts['positions'][0]['discounts']))

    def test_page_default_buttons_filters_catalog_and_scoped_reader(self):
        with patch('admin_motivation.how_calculated_views.how_calculated.report',side_effect=AssertionError('No forecast before selection')):
            page=self.client.get(self.url())
            self.assertEqual(self.client.get(self.url(),{'subdivision':'A','type':'Политики'}).context['people'],[])
        self.assertEqual(self.client.get(self.url(),{'author':['One','Two']}).status_code,400)
        self.assertEqual(page.status_code,200);self.assertEqual(page.context['mode'],'coefficients')
        self.assertContains(page,'Коэффициенты');self.assertContains(page,'Скидки')
        self.assertContains(self.client.get(reverse('motivation_reports'),{'year':'2026'}),'Как считается')
        with patch('admin_motivation.services.shareholder_scope.permits',return_value=False):
            self.assertEqual(service.report(self.run,QueryDict('currency=USD'),'coefficients',['Политики']),[])
        filtered=self.client.get(self.url(),{'author':'Nobody','view':'discounts'})
        self.assertEqual(filtered.status_code,200);self.assertEqual(filtered.context['people'],[])
        self.assertEqual(self.client.get(self.url(),{'view':'invalid'}).status_code,404)
        full=self.client.get(self.url(),{'period':'1','planning':'Missing','search':'Nobody'})
        self.assertEqual(full.context['people'],[])
        full=self.client.get(self.url(),{'subdivision':'A','type':'Политики','author':'One','period':'1','planning':'Missing','search':'Nobody'})
        self.assertEqual(len(full.context['people']),1)
        self.assertEqual(full.context['people'][0]['minimum'],D(2700))

    def test_finance_can_read_but_cannot_write_and_modeler_is_not_granted_2026_access(self):
        from django.contrib.auth.models import User,Group
        from base.access import ensure_roles,FINANCIER,MODELER
        ensure_roles()
        for role,expected in [(FINANCIER,200),(MODELER,403)]:
            user=User.objects.create_user('how-'+role)
            user.groups.add(Group.objects.get(name=role));self.client.force_login(user)
            self.assertEqual(self.client.get(self.url()).status_code,expected)
            self.assertIn(self.client.post(self.url(),{}).status_code,(403,405))



    def test_turnover_percent_ranks_rate_above_absolute_amount_and_is_currency_invariant(self):
        self.set_plans([fixtures.plan(Марка='Large amount',СуммаПланUSD=10000),
                        fixtures.plan(Марка='Higher percent',СуммаПланUSD=100,**{f'K{i}':'.05' for i in range(5)}),
                        fixtures.plan(Марка='No turnover',СуммаПланUSD=0)])
        for currency in ('USD','RUB'):
            person=service.report(self.run,QueryDict('currency='+currency),'coefficients',['Политики'])[0]
            self.assertEqual(person['positions'][0]['brand'],'Higher percent')
            self.assertEqual(person['positions'][0]['turnover_percent'],D('.05'))
            self.assertEqual(person['positions'][1]['turnover_percent'],D('.01'))
            self.assertIsNone(person['positions'][-1]['turnover_percent'])
            self.assertIsNone(person['positions'][-1]['rank'])
        query={'subdivision':'A','type':'Политики','author':'One','currency':'USD'}
        page=self.client.get(self.url(),query)
        self.assertContains(page,'% от оборота')
        self.assertContains(page,'Топ-5 по проценту')

    def test_turnover_percent_requires_positive_same_currency_basis(self):
        for plan,fx in [(D(0),D(90)),(D(-10),D(90)),(None,D(90)),(D(100),None),(D(100),D(0))]:
            self.assertIsNone(service.premium_ratio(D(10),plan,fx))
        self.assertEqual(service.premium_ratio(D(900),D(100),D(90)),D('.1'))


class HowCalculatedScopeTests(TestCase):
    from . import test_shareholder_role_access as _fixtures
    setUp=_fixtures.ShareholderRoleAccessTests.setUp
    login_role=_fixtures.ShareholderRoleAccessTests.login_role

    def test_scoped_employee_cannot_see_other_author_branch_or_kind(self):
        from .test_shareholder_role_access import OWN,OTHER
        from .services.plan_premium_forecast import VERSION
        from base.access import POLITICIAN
        self.run.metadata['plan_forecast_version']=VERSION
        self.run.configuration.update(quarter_share='80',year_share='20',forecast_usd_rub='90')
        self.run.save(update_fields=['metadata','configuration'])
        for kind,tag in [('Политики','pol'),('Продажи','sales')]:
            ShareholderSnapshot.objects.create(calculation=self.run,mode='combined',dataset='forecast_plan_'+tag,sequence=0,payload=[fixtures.plan(Подразделение=branch,АвторСделки=author,ТипКоэф=kind) for branch in ('A','B') for author in (OWN,OTHER)])
        self.login_role(POLITICIAN)
        url=reverse('motivation_how_calculated',args=[self.run.pk])
        page=self.client.get(url,{'subdivision':'A','type':'Политики','author':OWN})
        self.assertEqual(page.status_code,200)
        self.assertEqual([(p['branch'],p['author'],p['kind']) for p in page.context['people']],[('A',OWN,'Политики')])
        self.assertNotContains(page,OTHER)
        self.assertEqual(page.context['choices']['author'],[OWN])
        for query in ({'author':OTHER},{'subdivision':'B'},{'type':'Продажи'}):self.assertEqual(self.client.get(url,query).status_code,403)

    def test_short_guide_navigation_respects_employee_report_access(self):
        from base.access import POLITICIAN
        self.login_role(POLITICIAN)
        response=self.client.get(reverse('motivation_calculation_guide_2026',args=[self.run.pk]))
        self.assertEqual(response.status_code,200)
        navigation=response.context['navigation']
        self.assertTrue(any(item['title']=='На сегодня' for item in navigation))
        self.assertFalse(any(item['title']=='Обзор для генерального директора' for item in navigation))
        self.assertEqual([item['title'] for item in navigation if item['active']],['Как считается премия · кратко'])
