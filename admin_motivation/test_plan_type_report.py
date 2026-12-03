from datetime import date
from decimal import Decimal as D
import csv,io
from unittest.mock import patch
from django.test import TestCase
from django.urls import reverse
from base.testing import authorize_test_case
from .models import SalesPlanScenario,SalesPlanLine
from .services.plan_type_report import type_report,basis


def calculation(policy='80',sales='100',director='100',curator='100'):
    def amounts(value):return [str(value),'0','0','0','0']
    return {'Политики':{f'O{i}':{'usd':v} for i,v in enumerate(amounts(policy))},
            'Продажи':{f'O{i}':{'usd':v} for i,v in enumerate(amounts(sales))},
            'Директора':{'employees':[{'employee_id':i,'segment_amounts':amounts(director)} for i in (1,2)]},
            'Кураторы':{'employees':[{'employee_id':i,'subdivision':'A','segment_amounts':amounts(curator)} for i in (1,2)]}}


class PlanTypeReportTests(TestCase):
    def setUp(self):
        authorize_test_case(self)
        self.scenario=SalesPlanScenario.objects.create(title='План',source_version='Synthetic')
        for branch,amount in (('A',100),('B',200),('',300)):
            SalesPlanLine.objects.create(scenario=self.scenario,plan_date=date(2027,1,1),subdivision=branch,
                planning_group_sales='RAC',group='ERP',brand='Brand',amount_usd=amount,calculation=calculation())
        self.url=reverse('motivation_sales_plan',args=[self.scenario.pk])

    def test_subdivision_rows_use_saved_participation_bases_and_do_not_count_global_twice(self):
        with patch('admin_motivation.services.sales_plans.connect_database',side_effect=AssertionError('No DWH on report')):
            report=type_report(self.scenario,{})
        self.assertEqual([r['subdivision'] for r in report['type_rows']],['A','B'])
        self.assertEqual([v['amount'] for v in report['type_totals']],[160,200,200,200])
        self.assertEqual(report['common_plan'],300)
        self.assertIn('scope=types',report['export_url'])
        self.assertEqual(report['type_pending'],0)

    def test_zero_and_unknown_are_distinct_and_filters_apply_to_all_types(self):
        row=self.scenario.lines.get(subdivision='B');row.calculation=calculation(policy='0');row.calculation.pop('Кураторы');row.save(update_fields=['calculation'])
        result=type_report(self.scenario,{'subdivision':'B','brand':'Brand'})
        self.assertEqual([v['amount'] for v in result['type_totals']],[0,100,100,None])
        self.assertEqual(result['type_pending'],1)
        self.assertEqual(type_report(self.scenario,{'brand':'Missing'})['type_rows'],[])
        self.assertIn('brand=Brand',result['scope_links']['subdivisions'])

    def test_employees_share_one_base_and_physical_curator_bases_are_added_once(self):
        data=calculation()
        self.assertEqual(basis(data,'Директора'),100)
        data['Кураторы']['employees'].append({'subdivision':'B','segment_amounts':['50','0','0','0','0']})
        self.assertEqual(basis(data,'Кураторы'),150)
        data['Директора']['employees'][1]['segment_amounts']=['50','0','0','0','0']
        self.assertIsNone(basis(data,'Директора'))

    def test_excluded_department_keeps_only_saved_curator_participation(self):
        with patch('admin_motivation.services.subdivision_scope.included',side_effect=lambda branch,*args:branch!='B'):
            result=type_report(self.scenario,{})
        self.assertEqual(result['common_plan'],100)
        self.assertEqual([v['amount'] for v in result['type_totals']],[80,100,100,200])

    def test_page_third_tab_and_csv_match(self):
        page=self.client.get(self.url,{'scope':'types'})
        self.assertEqual(page.status_code,200)
        self.assertContains(page,'Деление плана по типам')
        self.assertContains(page,'id="plan-by-types"')
        self.assertNotContains(page,'id="period-report"')
        for mode in ('global','subdivisions'):
            self.assertContains(self.client.get(self.url,{'scope':mode}),'Деление плана по типам')
        response=self.client.get(self.url,{'scope':'types','subdivision':'A','export':'csv'})
        rows=list(csv.reader(io.StringIO(response.content.decode('utf-8-sig')),delimiter=';'))
        self.assertEqual(rows[1],['A','80','100','100','100'])
        self.assertEqual(rows[-1],['Итого','80','100','100','100'])

    def test_excel_button_and_export_preserve_filters_numbers_zero_and_unknown(self):
        from openpyxl import load_workbook
        row=self.scenario.lines.get(subdivision='B');row.calculation=calculation(policy='0');row.calculation.pop('Кураторы');row.save(update_fields=['calculation'])
        page=self.client.get(self.url,{'scope':'types','subdivision':'B','brand':'Brand'})
        self.assertContains(page,'Скачать Excel')
        link=page.context['excel_url']
        self.assertIn('subdivision=B',link);self.assertIn('brand=Brand',link)
        response=self.client.get(self.url+link)
        self.assertEqual(response.status_code,200)
        self.assertIn('.xlsx',response['Content-Disposition'])
        book=load_workbook(io.BytesIO(b''.join(response.streaming_content)));self.addCleanup(book.close);response.close()
        sheet=book.active
        self.assertEqual(list(sheet.values)[1],('B',0,100,100,'—'))
        self.assertEqual(list(sheet.values)[2],('Итого',0,100,100,'—'))
        self.assertEqual(sheet['B2'].data_type,'n')
        self.assertEqual(sheet.freeze_panes,'B2')



class CalculatedTypeReportTests(TestCase):
    from .test_sales_plans import SalesPlanTests as _fixture
    setUp=_fixture.setUp
    rows=_fixture.rows
    load=_fixture.load

    def test_native_calculation_freezes_bases_independently_of_later_coefficient_edits(self):
        from .services.sales_plans import calculate_plan
        from .models import SubdivisionCoeff
        self.load();calculate_plan(self.scenario.pk)
        before=type_report(self.scenario,{})
        self.assertEqual([v['amount'] for v in before['type_totals']],[1500,1500,0,0])
        SubdivisionCoeff.objects.all().update(motivation_coeff=0)
        self.assertEqual(type_report(self.scenario,{})['type_totals'],before['type_totals'])
