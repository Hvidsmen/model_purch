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

    def test_center_third_card_posts_to_existing_2027_calculator(self):
        page=self.client.get(reverse('motivation_main_calculations'))
        self.assertContains(page,'Расчёт 2027 — план 100%')
        self.assertContains(page,'plan2027_plan')
        self.assertContains(page,'plan2027_version')
        self.assertContains(page,'plan2027_usd_rub')
        self.assertContains(page,reverse('motivation_main_calculations')+'?year=2027')
        response=self.client.post(reverse('motivation_main_calculations')+'?year=2027',
            {'plan':self.plan.pk,'version':self.version.pk,'quarter_share':'80','usd_rub':'100'})
        self.assertEqual(response.status_code,302)
        saved=StaffPlanCalculation.objects.latest('created_at')
        self.assertEqual(saved.plan_id,self.plan.pk)
        self.assertEqual(saved.inputs['usd_rub'],'100')
        page=self.client.get(reverse('motivation_main_calculations'))
        self.assertContains(page,reverse('motivation_main_plan_report',args=[saved.pk]))
        for year in ('2026','2027'):
            report=self.client.get(reverse('motivation_reports'),{'year':year})
            self.assertNotContains(report,'aria-label="Год основного расчёта"')

    def test_all_four_kinds_equal_shares_and_no_global_double_count(self):
        SalesPlanLine.objects.create(scenario=self.plan,plan_date=date(2027,1,1),subdivision='',
            planning_group_sales='Global',group='Global',brand='Global',amount_usd=999999,segment_amounts={'O0':'999999'})
        run=calculate(self.plan.pk,self.version.pk,self.admin,usd_rub=80)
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
        run=calculate(self.plan.pk,self.version.pk,self.admin,usd_rub=80)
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
        run=calculate(self.plan.pk,self.version.pk,self.admin,usd_rub=80)
        rows=[r for r in run.result['rows'] if r['kind']=='Кураторы']
        self.assertEqual({r['subdivision']:D(r['total']) for r in rows},{self.a.subdivision_key:D(30),self.b.subdivision_key:D(40)})
        self.assertEqual({r['display_subdivision'] for r in rows},{self.a.subdivision_key})
        for kind,total in [('Политики',100),('Продажи',100),('Директора',200)]:
            staff=[r for r in run.result['rows'] if r['kind']==kind]
            self.assertEqual({r['subdivision'] for r in staff},{self.a.subdivision_key})
            self.assertEqual(sum((D(r['plan']) for r in staff),D(0)),D(1000))
            self.assertEqual(sum((D(r['total']) for r in staff),D(0)),D(total))
        self.assertFalse(any('ТЕРМОТРЕЙД: нет действующих' in w for w in run.result['warnings']))

    def test_merged_employee_assignments_are_deduplicated_and_source_rate_policy_is_honored(self):
        self.p1.subdivisions.add(self.b)
        self.director.subdivisions.add(self.b)
        self.b.merge_policy='source';self.b.save()
        for kind in ('Политики','Продажи'):
            rate=SubdivisionCoeff.objects.get(version=self.version,subdivision=self.a,type_coeff__type_coeff_name=kind)
            rate.pk=None;rate.subdivision=self.b;rate.motivation_coeff=.3;rate.save()
        self.line.source_subdivisions={self.b.subdivision_key:{'amount':'1000','segments':{'O0':'1000'},'channel':'Дилерский'}}
        self.line.save()
        run=calculate(self.plan.pk,self.version.pk,self.admin,usd_rub=80)
        for kind,count in [('Политики',2),('Продажи',1),('Директора',1)]:
            rows=[r for r in run.result['rows'] if r['kind']==kind]
            self.assertEqual(len(rows),count)
            self.assertEqual({r['subdivision'] for r in rows},{self.a.subdivision_key})
            self.assertEqual(sum((D(r['plan']) for r in rows),D(0)),D(1000))
            expected=200 if kind=='Директора' else 300
            self.assertEqual(sum((D(r['total']) for r in rows),D(0)),D(expected))


    def test_view_save_excel_and_permissions(self):
        url=reverse('motivation_staff_plan')
        response=self.client.post(url,{'plan':self.plan.pk,'version':self.version.pk,'quarter_share':80,'usd_rub':80})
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
        with self.assertRaises(ValidationError):calculate(empty.pk,self.version.pk,self.admin,usd_rub=80)
        self.line.segment_amounts={'O0':'10'};self.line.save()
        with self.assertRaises(ValidationError):calculate(self.plan.pk,self.version.pk,self.admin,usd_rub=80)
        self.line.segment_amounts={'O0':'1000','channels':{'Дилерский':['1000','0','0','0','0']}};self.line.save()
        SubdivisionDirectorCoeff.objects.filter(employee=self.director).delete()
        run=calculate(self.plan.pk,self.version.pk,self.admin,usd_rub=80)
        row=next(r for r in run.result['rows'] if r['kind']=='Директора')
        self.assertTrue(row['missing']);self.assertEqual(D(row['total']),0)

    def test_thirds_preserve_plan_and_fund_totals_and_other_year_is_ignored(self):
        third=PoliticianEmployee.objects.create(full_name='Третий');third.subdivisions.add(self.a)
        SalesPlanLine.objects.create(scenario=self.plan,plan_date=date(2026,1,1),subdivision=self.a.subdivision_key,
            planning_group_sales=self.good.planning_group_sales,group=self.good.group,brand=self.good.brand,
            amount_usd=88888,segment_amounts={'O0':'88888'})
        run=calculate(self.plan.pk,self.version.pk,self.admin,usd_rub=80)
        rows=[r for r in run.result['rows'] if r['kind']=='Политики']
        self.assertEqual(sum((D(r['plan']) for r in rows),D(0)),D(1000))
        self.assertEqual(sum((D(r['total']) for r in rows),D(0)),D(100))
        self.assertLessEqual(max(D(r['plan']) for r in rows)-min(D(r['plan']) for r in rows),D('.000002'))

    def test_missing_policy_rates_are_visible_and_zero_rates_are_valid(self):
        SubdivisionCoeff.objects.filter(type_coeff__type_coeff_name='Политики').delete()
        run=calculate(self.plan.pk,self.version.pk,self.admin,usd_rub=80)
        self.assertTrue(all(r['missing'] for r in run.result['rows'] if r['kind']=='Политики'))
        SubdivisionCoeff.objects.filter(type_coeff__type_coeff_name='Продажи').update(motivation_coeff=0)
        run=calculate(self.plan.pk,self.version.pk,self.admin,usd_rub=80)
        row=next(r for r in run.result['rows'] if r['kind']=='Продажи')
        self.assertFalse(row['missing']);self.assertEqual(D(row['total']),0)

    def test_modeler_can_run_and_read(self):
        from django.contrib.auth.models import User,Group
        from base.access import MODELER
        user=User.objects.create_user(username='staff-plan-modeler')
        user.groups.add(Group.objects.get_or_create(name=MODELER)[0])
        self.client.force_login(user)
        response=self.client.post(reverse('motivation_staff_plan'),{'plan':self.plan.pk,'version':self.version.pk,'quarter_share':70,'usd_rub':80})
        self.assertEqual(response.status_code,302)
        self.assertEqual(self.client.get(response.url).status_code,200)

    def test_rubles_use_saved_rate_for_every_period_and_excel(self):
        run=calculate(self.plan.pk,self.version.pk,self.admin,usd_rub=D('91.234567'))
        self.assertEqual(run.inputs['usd_rub'],'91.234567')
        self.assertEqual(D(run.result['total_rub']),D(run.result['total'])*D('91.234567'))
        for row in run.result['rows']:
            self.assertEqual(D(row['total_rub']),D(row['total'])*D('91.234567'))
            self.assertEqual(sum(map(D,row['quarters_rub']))+D(row['annual_rub']),D(row['total_rub']))
        url=reverse('motivation_staff_plan_result',args=[run.pk])
        self.assertContains(self.client.get(url),'Всего, RUB')
        from io import BytesIO
        from openpyxl import load_workbook
        response=self.client.get(url+'?excel=1')
        book=load_workbook(BytesIO(b''.join(response.streaming_content)))
        sheet=book['Мотивация 2027']
        self.assertEqual(sheet.cell(3,16).value,'Всего, RUB')
        self.assertAlmostEqual(sheet.cell(4,16).value,float(run.result['rows'][0]['total_rub']))
        # A saved result is not translated again using an external/current rate.
        self.line.amount_usd=2000;self.line.save()
        run.refresh_from_db()
        self.assertEqual(D(run.result['total_rub']),D(run.result['total'])*D('91.234567'))

    def test_invalid_rates_and_old_results_without_exchange_rate(self):
        for rate in [0,-1,'NaN','Infinity',1000001]:
            with self.assertRaises(ValidationError):
                calculate(self.plan.pk,self.version.pk,self.admin,usd_rub=rate)
        response=self.client.post(reverse('motivation_staff_plan'),{'plan':self.plan.pk,'version':self.version.pk,'quarter_share':80})
        self.assertEqual(response.status_code,200)
        self.assertEqual(StaffPlanCalculation.objects.count(),0)
        run=calculate(self.plan.pk,self.version.pk,self.admin,usd_rub=80)
        run.inputs.pop('usd_rub');run.result.pop('total_rub')
        for row in run.result['rows']:
            for key in ['quarters_rub','annual_rub','total_rub']:row.pop(key)
        for row in run.result['details']:row.pop('motivation_rub')
        run.save()
        url=reverse('motivation_staff_plan_result',args=[run.pk])
        self.assertContains(self.client.get(url),'курс не задан')
        self.assertEqual(self.client.get(url+'?excel=1').status_code,200)

    def test_unknown_dwh_keys_use_the_parent_calculation_name(self):
        self.line.source_subdivisions={
            'Д-Байкал-ДПП':{'amount':'300','segments':{'O0':'300'},'channel':'ДПП'},
            'another-raw-key':{'amount':'700','segments':{'O0':'700'},'channel':'Дилерский'}}
        self.line.save()
        run=calculate(self.plan.pk,self.version.pk,self.admin,usd_rub=80)
        policies=[r for r in run.result['rows'] if r['kind']=='Политики']
        self.assertEqual(sum((D(r['plan']) for r in policies),D(0)),D(1000))
        self.assertEqual(sum((D(r['total']) for r in policies),D(0)),D(70))
        sales=next(r for r in run.result['rows'] if r['kind']=='Продажи')
        self.assertEqual(D(sales['plan']),D(1000))
        self.assertEqual(D(sales['total']),D(100))
        self.assertFalse(any('Д-Байкал-ДПП' in r['subdivision'] for r in run.result['rows']))

    def test_source_name_metadata_takes_precedence_over_source_key(self):
        self.line.source_subdivisions={'unknown-key':{'amount':'1000','segments':{'O0':'1000'},'channel':'Дилерский','subdivision_name':self.a.subdivision_name}}
        self.line.save()
        run=calculate(self.plan.pk,self.version.pk,self.admin,usd_rub=80)
        self.assertEqual(D(run.result['total']),D(450))

    def test_optional_curator_assignments_do_not_warn_for_every_plan_row_and_totals_are_auditable(self):
        from django.utils import timezone
        self.employee.assigned_subdivisions().clear()
        self.plan.loaded_at=timezone.now();self.plan.save()
        run=calculate(self.plan.pk,self.version.pk,self.admin,usd_rub=80)
        self.assertFalse(any('Кураторы' in w and 'нет действующих сотрудников' in w for w in run.result['warnings']))
        self.assertEqual(D(run.result['totals_by_kind']['Кураторы']),0)
        self.assertEqual(sum(map(D,run.result['totals_by_kind'].values())),D(run.result['total']))
        self.assertEqual(run.inputs['plan_loaded_at'],self.plan.loaded_at.isoformat())
