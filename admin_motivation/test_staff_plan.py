from datetime import date
from decimal import Decimal as D
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from . import test_curators as fixtures
from .models import (SalesPlanScenario,SalesPlanLine,PoliticianEmployee,SalesEmployee,
    DirectorEmployee,CuratorEmployee,GlobalCoeff,GlobalDirectorCoeff,SubdivisionCoeff,
    SubdivisionDirectorCoeff,TypeCoeff,SegmentCoeff,VariationCalculate,StaffPlanCalculation)
from .services.staff_plan import calculate


class StaffPlanTests(TestCase):
    setUp_base = fixtures.CuratorTests.setUp
    save = fixtures.CuratorTests.save

    def setUp(self):
        self.setUp_base()
        self.plan=SalesPlanScenario.objects.create(title='План 2027',source_version='ERP')
        self.line=SalesPlanLine.objects.create(scenario=self.plan,plan_date=date(2027,1,1),
            subdivision=self.a.subdivision_key,planning_group_sales=self.good.planning_group_sales,
            group=self.good.group,brand=self.good.brand,amount_usd=1000,
            segment_amounts={'O0':'1000','O1':'0','O2':'0','O3':'0','O4':'0','channels':{'Дилерский':['1000','0','0','0','0']}})
        self.p1=PoliticianEmployee.objects.create(full_name='Первый')
        self.p2=PoliticianEmployee.objects.create(full_name='Второй')
        self.p1.subdivisions.add(self.a);self.p2.subdivisions.add(self.a)
        self.s1=SalesEmployee.objects.create(full_name='Продажа',subdivision=self.a)
        self.director=DirectorEmployee.objects.create(full_name='Директор')
        self.director.subdivisions.add(self.a)
        formula=VariationCalculate.objects.first()
        segment=SegmentCoeff.objects.get_or_create(segment_name='K0')[0]
        for name in ['Политики','Продажи']:
            kind=TypeCoeff.objects.get_or_create(type_coeff_name=name)[0]
            defaults=dict(motivation_coeff=.1,manager_coeff=1,variation_calculate=formula)
            GlobalCoeff.objects.create(version=self.version,goods=self.good,type_coeff=kind,segment=segment,**defaults)
            SubdivisionCoeff.objects.create(version=self.version,subdivision=self.a,goods=self.good,type_coeff=kind,segment=segment,**defaults)
        GlobalDirectorCoeff.objects.create(version=self.version,goods=self.good,k0=.2)
        SubdivisionDirectorCoeff.objects.create(version=self.version,goods=self.good,subdivision=self.a,employee=self.director,k0=.2)
        self.save(self.a,'5')
        self.empty=CuratorEmployee.objects.create(full_name='Без филиалов')

    def test_all_four_kinds_equal_shares_and_no_global_double_count(self):
        SalesPlanLine.objects.create(scenario=self.plan,plan_date=date(2027,1,1),subdivision='',
            planning_group_sales='Global',group='Global',brand='Global',amount_usd=999999,segment_amounts={'O0':'999999'})
        run=calculate(self.plan.pk,self.version.pk,self.admin)
        policies=[r for r in run.result['rows'] if r['kind']=='Политики']
        self.assertEqual([D(r['plan']) for r in policies],[D(500),D(500)])
        self.assertEqual([D(r['total']) for r in policies],[D(50),D(50)])
        totals={kind:sum((D(r['total']) for r in run.result['rows'] if r['kind']==kind),D(0)) for kind in ('Продажи','Директора','Кураторы')}
        self.assertEqual(totals,{'Продажи':D(100),'Директора':D(200),'Кураторы':D(50)})
        self.assertEqual(D(run.result['total']),D(450))
        self.assertTrue(any('Без филиалов' in w for w in run.result['warnings']))
        for row in run.result['rows']:
            self.assertEqual(sum(map(D,row['quarters']))+D(row['annual']),D(row['total']))

    def test_dates_archive_missing_rates_and_snapshot(self):
        self.p2.is_archived=True;self.p2.save()
        self.s1.started_on=date(2027,2,1);self.s1.save()
        self.director.subdivisions.clear()
        run=calculate(self.plan.pk,self.version.pk,self.admin)
        policies=[r for r in run.result['rows'] if r['kind']=='Политики']
        self.assertEqual(len(policies),1);self.assertEqual(D(policies[0]['plan']),D(1000))
        self.assertFalse(any(r['kind']=='Директора' for r in run.result['rows']))
        self.assertEqual(next(r['status'] for r in run.result['rows'] if r['kind']=='Продажи'),'Нет плана')
        self.line.amount_usd=9999;self.line.save()
        run.refresh_from_db();self.assertEqual(D(policies[0]['plan']),D(1000))

    def test_physical_curator_parts_not_repeated(self):
        self.save(self.b,'10')
        self.line.source_subdivisions={self.a.subdivision_key:{'amount':'600','segments':{'O0':'600'},'channel':'Дилерский'},
            self.b.subdivision_key:{'amount':'400','segments':{'O0':'400'},'channel':'Дилерский'}}
        self.line.save()
        run=calculate(self.plan.pk,self.version.pk,self.admin)
        rows=[r for r in run.result['rows'] if r['kind']=='Кураторы']
        self.assertEqual({r['subdivision']:D(r['total']) for r in rows},{self.a.subdivision_key:D(30),self.b.subdivision_key:D(40)})

    def test_view_save_excel_and_permissions(self):
        url=reverse('motivation_staff_plan')
        response=self.client.post(url,{'plan':self.plan.pk,'version':self.version.pk,'quarter_share':80})
        self.assertEqual(response.status_code,302)
        run=StaffPlanCalculation.objects.latest('pk')
        self.assertContains(self.client.get(response.url),'Расчёт №')
        exported=self.client.get(response.url+'?excel=1')
        from io import BytesIO
        from openpyxl import load_workbook
        workbook=load_workbook(BytesIO(b''.join(exported.streaming_content)))
        self.assertEqual(workbook.sheetnames,['Мотивация 2027','Проверки','Расшифровка'])
        from django.contrib.auth.models import User
        self.client.force_login(User.objects.create_user(username='unauthorized'))
        self.assertEqual(self.client.get(reverse('motivation_staff_plan_result',args=[run.pk])).status_code,403)

    def test_empty_year_invalid_segments_and_missing_personal_rates(self):
        empty=SalesPlanScenario.objects.create(title='Empty',source_version='Empty')
        with self.assertRaises(ValidationError):calculate(empty.pk,self.version.pk,self.admin)
        self.line.segment_amounts={'O0':'10'};self.line.save()
        with self.assertRaises(ValidationError):calculate(self.plan.pk,self.version.pk,self.admin)
        self.line.segment_amounts={'O0':'1000','channels':{'Дилерский':['1000','0','0','0','0']}};self.line.save()
        SubdivisionDirectorCoeff.objects.filter(employee=self.director).delete()
        run=calculate(self.plan.pk,self.version.pk,self.admin)
        row=next(r for r in run.result['rows'] if r['kind']=='Директора')
        self.assertTrue(row['missing']);self.assertEqual(D(row['total']),0)

    def test_thirds_preserve_plan_and_fund_totals_and_other_year_is_ignored(self):
        third=PoliticianEmployee.objects.create(full_name='Третий');third.subdivisions.add(self.a)
        SalesPlanLine.objects.create(scenario=self.plan,plan_date=date(2026,1,1),subdivision=self.a.subdivision_key,
            planning_group_sales=self.good.planning_group_sales,group=self.good.group,brand=self.good.brand,
            amount_usd=88888,segment_amounts={'O0':'88888'})
        run=calculate(self.plan.pk,self.version.pk,self.admin)
        rows=[r for r in run.result['rows'] if r['kind']=='Политики']
        self.assertEqual(sum((D(r['plan']) for r in rows),D(0)),D(1000))
        self.assertEqual(sum((D(r['total']) for r in rows),D(0)),D(100))
        self.assertLessEqual(max(D(r['plan']) for r in rows)-min(D(r['plan']) for r in rows),D('.000002'))

    def test_missing_policy_rates_are_visible_and_zero_rates_are_valid(self):
        SubdivisionCoeff.objects.filter(type_coeff__type_coeff_name='Политики').delete()
        run=calculate(self.plan.pk,self.version.pk,self.admin)
        self.assertTrue(all(r['missing'] for r in run.result['rows'] if r['kind']=='Политики'))
        SubdivisionCoeff.objects.filter(type_coeff__type_coeff_name='Продажи').update(motivation_coeff=0)
        run=calculate(self.plan.pk,self.version.pk,self.admin)
        row=next(r for r in run.result['rows'] if r['kind']=='Продажи')
        self.assertFalse(row['missing']);self.assertEqual(D(row['total']),0)

    def test_modeler_can_run_and_read(self):
        from django.contrib.auth.models import User,Group
        from base.access import MODELER
        user=User.objects.create_user(username='staff-plan-modeler')
        user.groups.add(Group.objects.get_or_create(name=MODELER)[0])
        self.client.force_login(user)
        response=self.client.post(reverse('motivation_staff_plan'),{'plan':self.plan.pk,'version':self.version.pk,'quarter_share':70})
        self.assertEqual(response.status_code,302)
        self.assertEqual(self.client.get(response.url).status_code,200)
