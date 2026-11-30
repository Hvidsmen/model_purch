"""Shareholder reports retain actual premiums with remaining-to-plan indicators and without projections."""
from io import BytesIO
from unittest.mock import patch
from django.test import TestCase
from openpyxl import load_workbook
from .test_shareholder_original_rules import OriginalSnapshotTests as Fixtures


class ShareholderNoTargetsTests(TestCase):
    setUp = Fixtures.setUp
    url = Fixtures.url

    def test_all_premium_views_keep_paid_amounts_and_remaining_without_forecasts(self):
        for kind in ('team', 'mine', 'registry', 'detail', 'executive'):
            with self.subTest(kind=kind), patch('admin_motivation.services.plan_premium_forecast.load', side_effect=AssertionError('Unused forecast scan')):
                response = self.client.get(self.url(kind), {'author': 'Иванов', 'type': 'Политики'})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.context['ledger']['total'], 1250)
                html = response.content.decode()
                for label in ('Прогноз при 100%', 'Прогноз премии при 100%', 'При 100% плана', 'До 100% плана'):
                    self.assertNotIn(label, html)
                self.assertNotIn('forecast_100', response.context['presentation'])
                if kind in ('team', 'detail'):
                    self.assertContains(response, 'Осталось до 100%')
                    self.assertContains(response, 'nr-target-card')
                if kind == 'mine':
                    self.assertContains(response, 'Сколько осталось до 100%')
                    self.assertContains(response, 'nr-goal-facts')
                    self.assertIn('data-matrix-plan-button', html)
                    self.assertIn('data-matrix-motivation-button', html)
                if kind == 'detail':
                    self.assertNotIn('extended_forecast', response.context['data'])
                    self.assertIn('В годовую премию', html)

    def test_all_excel_exports_keep_actual_premiums_without_projection_columns(self):
        for kind in ('team', 'mine', 'registry', 'detail', 'executive'):
            with self.subTest(kind=kind):
                response = self.client.get(self.url(kind), {'author': 'Иванов', 'type': 'Политики', 'export': 'xlsx'})
                self.assertEqual(response.status_code, 200)
                book = load_workbook(BytesIO(b''.join(response.streaming_content)), read_only=True)
                self.assertNotIn('Прогноз от плана', book.sheetnames)
                for sheet in book:
                    for row in sheet.iter_rows():
                        for cell in row:
                            if isinstance(cell.value, str):
                                self.assertNotIn('Прогноз при 100%', cell.value)
                                self.assertNotIn('При 100% плана', cell.value)
                book.close()
                response.close()

    def test_subdivision_formula_is_labeled_other_without_changing_totals(self):
        chunk = self.run.chunks.get(dataset='report_pol')
        for row in chunk.payload:
            row['VariationCalculate'] = 'Подразделение'
        chunk.save(update_fields=['payload'])
        gate = self.run.chunks.get(dataset='eligibility_pol')
        for row in gate.payload:
            row['VariationCalculate'] = 'Подразделение'
        gate.save(update_fields=['payload'])
        response = self.client.get(self.url('mine'), {'author': 'Иванов', 'type': 'Политики'})
        self.assertEqual(response.status_code, 200)
        groups = response.context['presentation']['product_sections'][0]['groups']
        self.assertEqual(groups[0]['formula_groups'][0]['label'], 'Остальное')
        self.assertEqual(response.context['ledger']['total'], 1250)
        self.assertContains(response, 'Осталось до')
