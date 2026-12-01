from decimal import Decimal as D
from datetime import date
from django.test import TestCase
from django.http import QueryDict
from django.urls import reverse
from . import test_staff_plan as fixtures
from . import test_curator_exceptions_2027 as exceptions
from .models import SalesPlanLine,CuratorCoefficient,CuratorEmployee
from .services.sales_plans import calculate_plan
from .services.plan_report import period_report


class PlanCuratorTests(TestCase):
    setUp=fixtures.StaffPlanTests.setUp
    setUp_base=fixtures.StaffPlanTests.setUp_base
    save=fixtures.StaffPlanTests.save
    excluded=exceptions.CuratorExceptionTests.excluded

    def global_input(self):
        SalesPlanLine.objects.create(scenario=self.plan,plan_date=self.line.plan_date,subdivision='',planning_group_sales=self.good.planning_group_sales,group=self.good.group,brand=self.good.brand,amount_usd=1000,amount_ddp_usd=500,segment_amounts={'O0':'1000'})

    def test_curators_use_physical_personal_rates_once_and_are_in_report_csv(self):
        self.save(self.b,'10')
        self.line.source_subdivisions={self.a.subdivision_key:{'amount':'600','segments':dict(O0='600',O1='0',O2='0',O3='0',O4='0')},self.b.subdivision_key:{'amount':'400','segments':dict(O0='400',O1='0',O2='0',O3='0',O4='0')}};self.line.save()
        self.global_input();calculate_plan(self.plan.pk)
        global_=self.plan.lines.get(subdivision='')
        self.assertEqual(global_.curators_usd,D(70))
        self.assertEqual(D(global_.calculation['Кураторы']['motivation']),70)
        self.assertEqual(global_.total_usd,global_.policies_usd+global_.sales_usd+global_.directors_usd+70)
        report=period_report(self.plan,'global',QueryDict())
        self.assertEqual(report['totals']['curators'],70)
        self.assertEqual(report['totals']['total'],global_.total_usd)
        response=self.client.get(reverse('motivation_sales_plan',args=[self.plan.pk]),{'export':'csv'})
        self.assertContains(response,'Кураторы USD')
        self.assertContains(self.client.get(reverse('motivation_sales_plan',args=[self.plan.pk])),'Кураторы')
        calculate_plan(self.plan.pk)
        self.assertEqual(self.plan.lines.get(subdivision='').curators_usd,D(70))

    def test_excluded_curator_only_plan_does_not_inflate_global_turnover(self):
        branch=self.excluded()
        SalesPlanLine.objects.create(scenario=self.plan,plan_date=date(2027,2,1),subdivision='Прочее',planning_group_sales=self.good.planning_group_sales,group=self.good.group,brand=self.good.brand,amount_usd=200,amount_ddp_usd=100,segment_amounts=dict(O0='200',O1='0',O2='0',O3='0',O4='0'),source_subdivisions={branch.subdivision_key:{'amount':'200','segments':dict(O0='200',O1='0',O2='0',O3='0',O4='0')}})
        self.global_input();calculate_plan(self.plan.pk)
        extra=self.plan.lines.get(subdivision='',plan_date=date(2027,2,1))
        self.assertEqual(extra.amount_usd,0)
        self.assertEqual(extra.curators_usd,10)
        self.assertEqual(len(extra.calculation['Кураторы']['employees']),1)
        for summary in (False,True):
            report=period_report(self.plan,'global',QueryDict(),include_details=not summary)
            self.assertEqual(report['totals']['plan'],1000)
            self.assertEqual(report['totals']['curators'],60)
        report=period_report(self.plan,'subdivisions',QueryDict())
        self.assertEqual(report['totals']['plan'],1000)
        self.assertEqual(report['totals']['curators'],60)
        self.assertNotContains(self.client.get(reverse('motivation_staff_plan')),'name="action" value="reload_plan"')

    def test_future_only_personal_rates_do_not_pay_previous_year_and_archive_is_respected(self):
        from .services.versions import create_version
        from .models import SalesPlanLine,CuratorEmployee,CuratorCoefficient
        future=create_version(date(2027,1,1),source_version=self.version.pk)
        person=CuratorEmployee.objects.create(full_name='Future curator')
        person.assigned_subdivisions().add(self.a)
        CuratorCoefficient.objects.create(version=future,employee=person,subdivision=self.a,goods=self.good,k0=D('.9'))
        self.global_input()
        for subdivision in (self.a.subdivision_key,''):
            SalesPlanLine.objects.create(scenario=self.plan,plan_date=date(2026,1,1),subdivision=subdivision,planning_group_sales=self.good.planning_group_sales,group=self.good.group,brand=self.good.brand,amount_usd=1000,amount_ddp_usd=500,segment_amounts={f'O{i}':'1000' if i==0 else '0' for i in range(5)})
        calculate_plan(self.plan.pk)
        self.assertEqual(self.plan.lines.get(subdivision='',plan_date=date(2026,1,1)).curators_usd,50)
        self.assertEqual(self.plan.lines.get(subdivision='',plan_date=date(2027,1,1)).curators_usd,950)
        person.is_archived=True;person.save()
        calculate_plan(self.plan.pk)
        self.assertEqual(self.plan.lines.get(subdivision='',plan_date=date(2027,1,1)).curators_usd,50)

    def test_subdivision_merge_invalidates_curator_snapshot_together_with_other_totals(self):
        from .services.subdivision_merge import apply
        self.global_input();calculate_plan(self.plan.pk)
        self.assertTrue(self.plan.lines.filter(curators_usd__isnull=False).exists())
        self.b.merged_into=None;self.b.save()
        apply(self.b.pk,self.a.pk,self.version.pk,'target')
        self.assertFalse(self.plan.lines.filter(curators_usd__isnull=False).exists())
