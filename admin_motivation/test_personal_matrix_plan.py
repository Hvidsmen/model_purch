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
        self.assertIn('data-matrix-plan-button="0"', html)
        self.assertIn('data-matrix-plan-button="total"', html)
        self.assertIn('План сотрудника, USD', html)
        self.assertIn('data-matrix-motivation-button="0"', html)
        self.assertIn('data-matrix-motivation-button="total"', html)
        self.assertIn('План мотивационный, USD', html)
        self.assertIn('Факт мотивационный, USD', html)
        self.assertIn('hidden data-matrix-motivation-cell="0"', html)
        self.assertIn('hidden data-matrix-plan-cell="0"', html)

    def test_ordinary_reports_keep_existing_columns(self):
        display, ledger = fixtures.PersonalMatrixForecastTests().data(False)
        html = render_to_string('admin_motivation/reports_next/_my_products.html',
                                dict(presentation=display, ledger=ledger))
        self.assertNotIn('data-matrix-plan-button', html)
        self.assertNotIn('data-matrix-plan-cell', html)
        self.assertNotIn('data-matrix-motivation-button', html)
        self.assertNotIn('data-matrix-motivation-cell', html)
