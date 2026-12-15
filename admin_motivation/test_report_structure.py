from copy import deepcopy
from datetime import date
from decimal import Decimal
from unittest.mock import patch
from django.core.exceptions import ValidationError
from django.test import TestCase,SimpleTestCase,override_settings
from django.urls import reverse
from django.contrib.auth.models import User,Group
from base.access import FINANCIER
from . import test_shareholders as fixture
from .models import Chanel,Subdivision,PremiumDistribution,StaffPlanCalculation,GlobalCoeffVersion,SalesPlanScenario
from .services import distribution_sources as sources


class MainStructureTests(TestCase):
    setUp=fixture.SnapshotTests.setUp

    def test_default_reports_use_frozen_main_and_legacy_catalog_is_separate(self):
        response=self.client.get(reverse('motivation_reports'))
        self.assertContains(response,'Отчёты основного расчёта · 2026')
        self.assertContains(response,'Моя премия')
        self.assertIn('configuration',response.context['run'].get_deferred_fields())
        self.assertIn('metadata',response.context['run'].get_deferred_fields())
        self.assertContains(response,reverse('motivation_shareholder_report',args=[self.run.pk,'team']))
        self.assertNotIn(reverse('motivation_report_next',args=['team']),[card['url'] for card in response.context['cards']])
        legacy=self.client.get(reverse('motivation_moscow_reports'))
        self.assertContains(legacy,'Д-Москва 2026 · Отчёты')
        self.assertNotContains(legacy,'Дополнительные отчёты')
        self.assertNotContains(legacy,'section=additional')
        old_link=self.client.get(reverse('motivation_moscow_reports'),{'section':'additional'})
        self.assertContains(old_link,reverse('motivation_report_next',args=['team']))
        self.assertNotContains(old_link,'Дополнительные отчёты')
        self.assertContains(legacy,'Моя премия')
        self.assertContains(legacy,reverse('motivation_report_next',args=['team']))
        self.assertEqual(self.client.get(reverse('motivation_reports'),{'year':'2028'}).status_code,404)

    def test_main_calc_year_pages_and_history_links(self):
        page=self.client.get(reverse('motivation_main_calculations'),{'year':'2026'})
        self.assertContains(page,'Основной расчёт · 2026')
        self.assertContains(page,'source_job')
        page=self.client.get(reverse('motivation_main_calculations'),{'year':'2027'})
        self.assertContains(page,'Основной расчёт · 2027')
        self.assertContains(page,'100%')
        self.assertContains(page,'Квартальная доля')

    def plan(self):
        plan=SalesPlanScenario.objects.create(title='План 2027',source_version='Plan')
        version=GlobalCoeffVersion.objects.create(title='2027',effective_from=date(2027,1,1))
        rows=[dict(kind='Политики',subdivision='Д-Москва',name='Иванов',plan='1000',quarters=['1','2','3','4'],annual='5',total='15',total_rub='1500',status='Рассчитано')]
        return StaffPlanCalculation.objects.create(plan=plan,version=version,created_by=self.user,
            inputs={'plan_title':'План 2027','version_title':'2027','quarter_share':'80','usd_rub':'100'},result={'rows':rows,'details':[],'warnings':[]})

    def test_2027_report_reads_saved_plan_and_export(self):
        run=self.plan()
        page=self.client.get(reverse('motivation_reports'),{'year':'2027'})
        self.assertContains(page,reverse('motivation_main_plan_report',args=[run.pk]))
        page=self.client.get(reverse('motivation_main_plan_report',args=[run.pk]))
        self.assertContains(page,'Иванов');self.assertEqual(page.context['total'],Decimal(15))
        response=self.client.get(reverse('motivation_main_plan_report',args=[run.pk]),{'excel':'1'})
        self.assertEqual(response.status_code,200);response.close()
        person=User.objects.create_user('structure-finance');person.groups.add(Group.objects.get(name=FINANCIER))
        self.client.force_login(person)
        self.assertEqual(self.client.get(reverse('motivation_reports')).status_code,200)
        self.assertEqual(self.client.get(reverse('motivation_main_plan_report',args=[run.pk])).status_code,200)

    def test_scoped_plan_report_and_excel_do_not_leak_other_employees(self):
        from base.access import POLITICIAN
        from base.models import MotivationReportAccess
        run=self.plan()
        run.result['rows'].append({**run.result['rows'][0],'name':'Чужой Сотрудник','total':'999'})
        run.save()
        channel=Chanel.objects.create(chanel_name='Plan access')
        branch=Subdivision.all_objects.create(subdivision_key='Д-Москва',subdivision_name='Д-Москва',subdivision_global='Москва',chanel=channel)
        user=User.objects.create_user('plan-reader');user.groups.add(Group.objects.get(name=POLITICIAN))
        MotivationReportAccess.objects.create(user=user,subdivision=branch,deal_author='Иванов')
        self.client.force_login(user)
        page=self.client.get(reverse('motivation_main_plan_report',args=[run.pk]))
        self.assertEqual(page.status_code,200);self.assertContains(page,'Иванов');self.assertNotContains(page,'Чужой Сотрудник')
        self.assertEqual(page.context['total'],Decimal(15))
        response=self.client.get(reverse('motivation_main_plan_report',args=[run.pk]),{'excel':'1'})
        self.assertNotContains(page,'?excel=1')
        self.assertEqual(response.status_code,403)


class DistributionSourceTests(TestCase):
    def setUp(self):
        fixture.SnapshotTests.setUp(self)
        channel=Chanel.objects.create(chanel_name='Structure')
        self.moscow=Subdivision.all_objects.create(subdivision_key='Д-Москва',subdivision_name='Д-Москва',subdivision_global='Москва',chanel=channel)
        self.region=Subdivision.all_objects.create(subdivision_key='Д-Ростов',subdivision_name='Д-Ростов',subdivision_global='Ростов',chanel=channel)
        for chunk in self.run.chunks.all():
            payload=deepcopy(chunk.payload)
            for row in payload:row['Подразделение']='Д-Ростов'
            chunk.payload=payload;chunk.save()
        self.run.configuration['fao_reviews']={};self.run.metadata={'manager_correction_mode':'period-unified-v1','branches':['Д-Ростов','Д-Москва']};self.run.save()
        from .services.closing_coefficient import confirm
        confirm(self.user,self.region,2026,1,'.8')

    def test_main_distribution_uses_snapshot_then_ceo_then_director_kpi(self):
        from .services import premium_distribution as allocation
        with patch('admin_motivation.conns.connect_database',side_effect=AssertionError('No live SQL')):
            batch=sources.create(self.user,self.run,self.region,1,'USD')
        self.assertIsNone(batch.execution_id);self.assertEqual(batch.shareholder_calculation_id,self.run.pk)
        before=next(r for r in batch.rows if r['kind']=='Политики')
        self.assertEqual(Decimal(before['original']),Decimal(72))
        changes={r['id']:{'amount':r['amount'],'comment':''} for r in batch.rows}
        batch=allocation.update(self.user,batch.pk,batch.revision,changes,action='confirm_kpi',addition={'kinds':{'Политики':'.5'}})
        self.assertEqual(Decimal(next(r for r in batch.rows if r['kind']=='Политики')['original']),Decimal(36))
        with self.assertRaises(ValidationError):sources.create(self.user,self.run,self.region,1,'USD')
        for action in ('go_policies','complete'):
            changes={r['id']:{'amount':r['amount'],'comment':''} for r in batch.rows}
            batch=allocation.update(self.user,batch.pk,batch.revision,changes,action=action)
        self.assertEqual(batch.state,'completed')
        from django.http import QueryDict
        from .services.shareholder_reports import data_for
        ledger=data_for(self.run,QueryDict('period=1&type=Политики'),detailed=False,include_forecast=False)
        self.assertEqual(ledger['rows'][0]['distributed_total'],Decimal(36))
        from .services.distribution_reporting import apply
        legacy=[{**ledger['rows'][0]}]
        apply(legacy,sources.main_execution(self.run),'Политики',{'Currency':'USD'},['1'])
        self.assertIsNone(legacy[0]['distributed_total'])
        response=self.client.get(reverse('motivation_distribution_detail',args=[batch.pk]),{'export':'xlsx'})
        self.assertEqual(response.status_code,200);response.close()

    def test_moscow_2026_can_never_be_paid_from_main_snapshot(self):
        with self.assertRaisesMessage(ValidationError,'только по расчёту'):
            sources.create(self.user,self.run,self.moscow,1,'USD')

    def test_ceo_metrics_take_department_from_frozen_main_and_keep_sources_separate(self):
        from .models import ShareholderSnapshot
        from .services.closing_plan_fact import load
        ShareholderSnapshot.objects.create(calculation=self.run,mode='combined',dataset='dept_sales',sequence=0,payload=[
            {'Подразделение':'Д-Ростов','Год':2026,'КварталМотивации':'1 Квартал','Plan_':'1000','Fact_':'900'},
            {'Подразделение':'Д-Москва','Год':2026,'КварталМотивации':'1 Квартал','Plan_':'9999','Fact_':'9999'}])
        self.assertEqual(load(sources.main_execution(self.run),1),{'д-ростов':{'plan':Decimal(1000),'fact':Decimal(900)}})

    def test_legacy_source_rejects_other_branches_and_first_three_quarters(self):
        from .models import MotivationExecution
        from .services.premium_distribution import create
        from uuid import uuid4
        from django.utils import timezone
        execution=MotivationExecution.objects.create(run_id=uuid4(),job_key=uuid4(),started_at=timezone.now(),state='completed',parameters={'fact_year':2026})
        for branch,period in [(self.region,4),(self.moscow,1)]:
            with self.assertRaisesMessage(ValidationError,'IV квартала и года'):
                create(self.user,execution,branch,period,'USD')


class LegacyMoscowModeTests(SimpleTestCase):
    @override_settings(MOTIVATION_MAIN_ALL_QUARTERS=True,MOTIVATION_MAIN_ALL_SUBDIVISIONS=True)
    def test_legacy_mode_cannot_be_reexpanded_by_old_switches(self):
        from .services.main_quarter_mode import enabled,all_subdivisions,periods
        self.assertFalse(enabled());self.assertFalse(all_subdivisions());self.assertEqual(periods(),('4','5'))


class LatestMainReportTests(TestCase):
    setUp=fixture.SnapshotTests.setUp
    plan=MainStructureTests.plan
    def test_latest_completed_unarchived_2026_is_used_even_with_old_selection(self):
        from .models import ShareholderCalculation
        def create(**changes):
            return ShareholderCalculation.objects.create(name='New main',as_of=date(2026,12,1),
                scenario='combined',quarters=[1,2,3,4],source_job=self.run.source_job,
                created_by=self.user,**changes)
        latest=create(state='completed')
        create(state='completed',is_archived=True)
        create(state='running')
        for snapshot in (str(self.run.pk),'invalid'):
            page=self.client.get(reverse('motivation_reports'),{'snapshot':snapshot})
            self.assertEqual(page.context['run'],latest)
            self.assertContains(page,reverse('motivation_shareholder_report',args=[latest.pk,'team']))
            self.assertNotContains(page,'name="snapshot"')
            self.assertNotContains(page,'Последний сохранённый расчёт')
            self.assertContains(page,'report-illustrations/team.svg')

    def test_latest_saved_2027_is_used_even_with_old_selection(self):
        old=self.plan()
        latest=StaffPlanCalculation.objects.create(plan=old.plan,version=old.version,created_by=self.user,
            inputs=old.inputs,result=old.result)
        page=self.client.get(reverse('motivation_reports'),{'year':'2027','snapshot':old.pk})
        self.assertEqual(page.context['run'],latest)
        self.assertContains(page,reverse('motivation_main_plan_report',args=[latest.pk]))
        self.assertNotContains(page,'name="snapshot"')
        self.assertEqual(self.client.get(reverse('motivation_main_plan_report',args=[old.pk])).status_code,200)


class AutomaticDistributionTests(TestCase):
    def setUp(self):
        from .models import MainCalculationJob
        DistributionSourceTests.setUp(self)
        self.run.main_job, _ = MainCalculationJob.objects.get_or_create(pk=1)
        self.run.save(update_fields=['main_job'])

    def test_fao_readiness_uses_the_same_run_as_distribution(self):
        from .models import FaoReview
        from .services.fao_review import readiness, ensure_ready
        review = FaoReview.objects.create(subdivision=self.region, year=2026, quarter=1, state='completed')
        self.assertFalse(readiness([self.region], 2026, 1)[self.region.pk])
        self.run.configuration['fao_reviews'] = {f'{self.region.pk}:2026:1': review.pk}
        self.run.save()
        self.assertTrue(readiness([self.region], 2026, 1)[self.region.pk])
        ensure_ready(self.region, 2026, 1)

    def test_shareholder_scenario_never_overrides_main_run(self):
        first = self.run.pk
        self.run.pk = None
        self.run.main_job = None
        self.run.save()
        self.assertEqual(sources.main_source(2026, 1)[0].pk, first)

    def test_year_requires_all_quarters_and_december_end(self):
        self.run.as_of = date(2026, 12, 31)
        self.run.quarters = [4]
        self.run.save()
        self.assertFalse(sources.main_source(2026, 5)[1])
        self.assertTrue(sources.main_source(2026, 4)[1])
        self.run.quarters = [1, 2, 3, 4]
        self.run.save()
        self.assertTrue(sources.main_source(2026, 5)[1])

    def test_start_uses_displayed_main_run_without_manual_selection(self):
        url = reverse('motivation_distributions')
        page = self.client.get(url, self.request_data())
        self.assertContains(page, f'name="displayed_run" value="{self.run.pk}"')
        response = self.client.post(url, dict(self.request_data(), displayed_run=str(self.run.pk)))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(PremiumDistribution.objects.get().shareholder_calculation_id, self.run.pk)

    def request_data(self, period=1):
        return dict(year=2026, period=period, subdivision=self.region.pk, currency='USD')

    def test_one_source_for_preview_and_start_even_with_old_form(self):
        from .closing_details_views import baseline
        url = reverse('motivation_distributions')
        first = self.run.pk
        self.run.pk = None
        self.run.as_of = date(2026, 2, 1)
        self.run.save()
        page = self.client.get(url, self.request_data())
        self.assertNotContains(page, 'name="main_snapshot"')
        self.assertNotContains(page, 'name="source_family"')
        self.assertEqual(page.context['displayed_run'].pk, first)
        with patch('admin_motivation.services.execution_tracking.latest_for_report',return_value=None), patch.object(sources,'main_baseline',return_value=[]):
            self.assertEqual(baseline(2026,1,'USD')[1].pk, first)
        with patch.object(sources,'create') as create:
            create.return_value.pk = 1
            response = self.client.post(url, dict(self.request_data(),source_family='moscow_2026',main_snapshot=self.run.pk))
            self.assertEqual(response.status_code,302)
            self.assertEqual(create.call_args.args[1].pk, first)

    def test_incomplete_year_preview_and_stale_page_cannot_start(self):
        url = reverse('motivation_distributions')
        with patch.object(sources,'create') as create:
            self.assertContains(self.client.post(url,self.request_data(5)), 'Нет завершённого основного расчёта')
            self.assertContains(self.client.post(url,dict(self.request_data(),displayed_run='old')), 'Основной расчёт изменился')
            create.assert_not_called()

    def test_archived_failed_and_missing_quarter_are_excluded(self):
        for state,archived,quarters in [('failed',False,[1]),('completed',True,[1]),('completed',False,[2])]:
            self.run.state, self.run.is_archived, self.run.quarters = state,archived,quarters
            self.run.save()
            self.assertEqual(sources.main_source(2026,1),(None,False))
