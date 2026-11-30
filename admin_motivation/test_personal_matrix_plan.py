from django.test import SimpleTestCase
from django.template.loader import render_to_string
from . import test_personal_matrix_forecast as fixtures


class PersonalMatrixPlanTests(SimpleTestCase):
    def test_plan_and_fact_use_saved_execution_basis(self):
        display, ledger = fixtures.PersonalMatrixForecastTests().data()
        section = display['product_sections'][0]
        group = section['groups'][0]
        for row in [group, *group['execution_rows']]:
            metric = row['metrics'][0]
            self.assertIn('plan', metric)
            self.assertIn('fact', metric)
            if metric['plan']:
                self.assertEqual(metric['ratio'], metric['fact'] / metric['plan'])
            self.assertEqual(row['total_metrics']['plan'], metric['plan'])
            self.assertEqual(row['total_metrics']['fact'], metric['fact'])
        html = render_to_string('admin_motivation/reports_next/_my_products.html',
                                dict(presentation=display, ledger=ledger, shareholder_report=True))
        self.assertNotIn('data-matrix-plan-button="0"', html)
        self.assertNotIn('data-matrix-plan-button="total"', html)
        self.assertNotIn('План сотрудника, USD', html)
        self.assertIn('data-matrix-motivation-button="0"', html)
        self.assertIn('data-matrix-motivation-button="total"', html)
        self.assertIn('План мотивационный, USD', html)
        self.assertIn('Факт мотивационный, USD', html)
        self.assertIn('hidden data-matrix-motivation-cell="0"', html)
        self.assertNotIn('hidden data-matrix-plan-cell="0"', html)

    def test_ordinary_reports_keep_existing_columns(self):
        display, ledger = fixtures.PersonalMatrixForecastTests().data(False)
        html = render_to_string('admin_motivation/reports_next/_my_products.html',
                                dict(presentation=display, ledger=ledger))
        self.assertNotIn('data-matrix-plan-button', html)
        self.assertNotIn('data-matrix-plan-cell', html)
        self.assertNotIn('data-matrix-motivation-button', html)
        self.assertNotIn('data-matrix-motivation-cell', html)

    def test_execution_rows_do_not_show_plan_fact_in_employee_columns(self):
        row={'metrics':[{'plan':12345,'fact':6789}],'total_metrics':{'plan':12345,'fact':6789}}
        context=dict(row=row,section={},presentation={},shareholder_report=True)
        employee=render_to_string('admin_motivation/reports_next/_my_matrix_values.html',context)
        self.assertIn('12\u00a0345,00',employee)
        self.assertIn('6\u00a0789,00',employee)
        execution=render_to_string('admin_motivation/reports_next/_my_matrix_values.html',dict(context,hide_execution_plan_fact=True))
        self.assertNotIn('12\u00a0345,00',execution)
        self.assertNotIn('6\u00a0789,00',execution)
        self.assertEqual(execution.count('data-matrix-plan-cell='),0)
        self.assertEqual(execution.count('data-matrix-motivation-cell='),4)
