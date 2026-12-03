from io import BytesIO
from decimal import Decimal as D
from django.test import TestCase
from openpyxl import load_workbook
from . import test_personal_matrix_premiums as fixtures
from .services.premium_field_rules import ACCRUED,MINIMUM,ANNUAL,POTENTIAL,BONUS


class RegistryPremiumTests(TestCase):
    setUp=fixtures.PersonalMatrixPremiumTests.setUp
    prepare=fixtures.PersonalMatrixPremiumTests.prepare
    url=fixtures.PersonalMatrixPremiumTests.url

    def page(self,**params):
        query=dict(type='Политики',subdivision='Д-Москва',period=['1','2','3','4','5'],currency='USD');query.update(params)
        return self.client.get(self.url('registry'),query)

    def test_cards_and_employee_values_follow_team_rules_in_both_currencies(self):
        self.prepare()
        for currency,fx in [('USD',D(1)),('RUB',D(90))]:
            response=self.page(currency=currency);self.assertEqual(response.status_code,200)
            display=response.context['presentation'];ledger=response.context['ledger']
            self.assertTrue(display['team_premium_rules'])
            self.assertEqual(display['minimum_plan'],80*fx)
            self.assertEqual(display['total'],ledger['total'])
            self.assertEqual(display['annual_accrual'],250*fx)
            for label in (ACCRUED,MINIMUM,ANNUAL,POTENTIAL):self.assertContains(response,label)
            self.assertNotContains(response,'Годовая доплата за кварталы</th>')
            self.assertNotContains(response,'План-факт мотивации')
            self.assertNotContains(response,'Для проверки финансистом')
            self.assertContains(response,'Найти сотрудника во всём отчёте')
            employee=display['team_sections'][0]['rows'][0]
            cells={c['code']:{m['label']:m['value'] for m in c['metrics']} for c in employee['shareholder_premium_cells']}
            self.assertEqual(cells['total'][ACCRUED],ledger['total'])
            self.assertEqual(cells['total'][MINIMUM],80*fx)
            self.assertEqual(cells['annual']['В годовую за кварталы'],250*fx)
            self.assertNotIn(BONUS,cells['annual'])
            self.assertEqual(cells['3'][POTENTIAL],300*fx)

    def test_excel_summary_and_people_use_current_fields(self):
        self.prepare()
        response=self.page(export='xlsx')
        book=load_workbook(BytesIO(b''.join(response.streaming_content)));response.close()
        try:
            for name in ('Сводка','Политики'):
                rows=list(book[name].values);headers=rows[4]
                self.assertTrue(any(MINIMUM in str(h) for h in headers))
                self.assertTrue(any(ACCRUED in str(h) for h in headers))
                index=next(i for i,h in enumerate(headers) if h and 'Итого за выбранные периоды' in h and ACCRUED in h)
                self.assertEqual(rows[5][index],1250)
                minimum=next(i for i,h in enumerate(headers) if h and 'Итого за выбранные периоды' in h and MINIMUM in h)
                self.assertEqual(rows[5][minimum],80)
        finally:book.close()

    def test_year_only_keeps_quarter_contributions_and_selected_minimum(self):
        self.prepare()
        response=self.page(period=['5']);display=response.context['presentation']
        self.assertEqual(display['minimum_plan'],16)
        cells=display['team_sections'][0]['rows'][0]['shareholder_premium_cells']
        annual=next(c for c in cells if c['code']=='annual')
        self.assertEqual(next(m['value'] for m in annual['metrics'] if m['label']=='В годовую за кварталы'),250)
