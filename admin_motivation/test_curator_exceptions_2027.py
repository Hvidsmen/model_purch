from decimal import Decimal as D
from django.test import TestCase
from django.urls import reverse
from . import test_staff_plan as fixtures
from .models import Subdivision, CuratorEmployee, CuratorCoefficient, MotivationSubdivisionExclusion
from .services.staff_plan import calculate
from .services.sales_plans import source_sql, curator_exception_keys_2027, load_plan


class CuratorExceptionTests(TestCase):
    setUp = fixtures.StaffPlanTests.setUp
    setUp_base = fixtures.StaffPlanTests.setUp_base
    save = fixtures.StaffPlanTests.save

    def excluded(self):
        branch=Subdivision.all_objects.create(subdivision_key='Катюша',subdivision_name='Прочее',
            subdivision_global='Прочее',chanel=self.a.chanel)
        MotivationSubdivisionExclusion.objects.update_or_create(subdivision_name='Прочее',defaults={'enabled':True})
        self.employee.assigned_subdivisions().add(branch)
        self.employee.included_excluded_2027.add(branch)
        self.save(branch,'5')
        return branch

    def test_only_selected_curator_receives_excluded_branch_and_frozen_result(self):
        branch=self.excluded()
        other=CuratorEmployee.objects.create(full_name='Другой куратор')
        other.assigned_subdivisions().add(branch)
        CuratorCoefficient.objects.create(version=self.version,goods=self.good,subdivision=branch,employee=other,k0=D('.9'))
        self.line.subdivision='Прочее'
        self.line.source_subdivisions={'Катюша':{'amount':'1000','segments':{'O0':'1000'},'channel':'Дилерский'}}
        self.line.save()
        run=calculate(self.plan.pk,self.version.pk,self.admin,usd_rub=90)
        rows=[r for r in run.result['rows'] if r['subdivision']=='Катюша']
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]['employee_id'],self.employee.pk)
        self.assertEqual(D(rows[0]['total']),50)
        self.assertEqual(D(rows[0]['total_rub']),4500)
        self.assertFalse(any('нет действующих сотрудников' in w for w in run.result['warnings']))
        self.assertIn([self.employee.pk,branch.pk],run.inputs['curator_exceptions_2027'])
        self.employee.included_excluded_2027(manager='all_objects').clear()
        another=calculate(self.plan.pk,self.version.pk,self.admin,usd_rub=90)
        self.assertFalse(any(r['subdivision']=='Катюша' for r in another.result['rows']))
        run.refresh_from_db();self.assertEqual(D(rows[0]['total']),50)

    def test_form_roundtrip_and_reject_unassigned_exception(self):
        branch=self.excluded()
        url=reverse('motivation_curators')+f'?employee={self.employee.pk}'
        response=self.client.get(url)
        self.assertEqual(list(response.context['form'].initial['included_excluded_2027']),[branch.pk])
        response=self.client.post(url,{'full_name':self.employee.full_name,
            'subdivisions':[self.a.pk,branch.pk],'included_excluded_2027':[branch.pk]})
        self.assertEqual(response.status_code,302)
        response=self.client.post(url,{'full_name':self.employee.full_name,
            'subdivisions':[self.a.pk],'included_excluded_2027':[branch.pk]})
        self.assertEqual(response.status_code,200)
        self.assertContains(response,'только для назначенного подразделения')
        self.assertTrue(self.employee.included_excluded_2027.through.objects.filter(curatoremployee=self.employee).exists())
        response=self.client.post(url,{'full_name':self.employee.full_name,'subdivisions':[self.a.pk]})
        self.assertEqual(response.status_code,302)
        self.assertFalse(self.employee.included_excluded_2027.through.objects.filter(curatoremployee=self.employee).exists())

    def test_sql_import_is_opt_in_year_bounded_and_current_assignment_only(self):
        branch=self.excluded()
        normal=source_sql('erp')
        extended=source_sql('erp',curator_2027=True)
        self.assertNotIn("s.SubdivisionKey IN(N'Катюша')",normal)
        self.assertIn("s.SubdivisionKey IN(N'Катюша')",extended)
        self.assertIn("ps.Период >= '20270101'",extended)
        self.assertIn("ps.Период < '20280101'",extended)
        self.assertEqual(curator_exception_keys_2027(),{'Катюша'})
        self.employee.assigned_subdivisions().remove(branch)
        self.assertEqual(curator_exception_keys_2027(),set())

    def test_import_preserves_exception_source_and_excludes_it_from_global_plan(self):
        from datetime import date
        from unittest.mock import patch, Mock
        from .services.sales_plans import load_plan
        self.excluded()
        connection=Mock();cursor=Mock()
        columns=['Subdivision','SubdivisionKey','Chanel','PlanningGroupSalesERP','GroupERP','Марка(Бренд)','Date_','AmountUSD','AmountDDP_USD',*[f'USD_O{i}' for i in range(5)]]
        cursor.description=[(column,) for column in columns]
        cursor.fetchmany.side_effect=[[
            ('Прочее','Катюша','Дилерский','1. RAC','Split','AX',date(2027,1,1),1000,500,1000,0,0,0,0),
            ('Прочее','Катюша','Дилерский','1. RAC','Split','AX',date(2026,1,1),900,450,900,0,0,0,0),
            (self.a.subdivision_name,self.a.subdivision_key,'Дилерский','1. RAC','Split','AX',date(2027,1,1),2000,500,2000,0,0,0,0)],[]]
        with patch('admin_motivation.services.plan_summary_groups.ensure_summary_groups'):
            load_plan(self.plan.pk,connector=lambda *args:(connection,cursor))
        self.assertEqual(self.plan.lines.filter(subdivision='Прочее').count(),1)
        self.assertEqual(self.plan.lines.get(subdivision='').amount_usd,2000)
        self.assertIn('Катюша',self.plan.lines.get(subdivision='Прочее').source_subdivisions)
        self.assertIn("s.SubdivisionKey IN(N'Катюша')",cursor.execute.call_args.args[0])
        from .services.sales_plans import calculate_plan
        calculate_plan(self.plan.pk)
        self.assertEqual(self.plan.lines.get(subdivision='').amount_usd,2000)
        self.assertEqual(self.plan.lines.get(subdivision='Прочее').amount_usd,1000)
        run=calculate(self.plan.pk,self.version.pk,self.admin,usd_rub=90)
        self.assertEqual(D(next(r['total'] for r in run.result['rows'] if r['subdivision']=='Катюша')),50)

    def test_missing_exception_plan_warning_identifies_selected_plan_without_obsolete_reload_instruction(self):
        self.excluded()
        run=calculate(self.plan.pk,self.version.pk,self.admin,usd_rub=80)
        warnings=[w for w in run.result['warnings'] if 'Катюша' in w]
        self.assertEqual(len(warnings),1)
        self.assertIn(self.plan.title,warnings[0])
        self.assertIn('нет строк за 2027',warnings[0])
        self.assertNotIn('обновите план с персональными исключениями',warnings[0])
