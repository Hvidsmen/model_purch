from copy import deepcopy
from io import BytesIO
from decimal import Decimal as D
from django.test import TestCase
from openpyxl import load_workbook
from . import test_personal_matrix_premiums as fixtures
from .services.premium_field_rules import ACCRUED,MINIMUM,ANNUAL,POTENTIAL,BONUS
from .models import ShareholderSnapshot


class TeamPremiumRuleTests(TestCase):
    setUp=fixtures.PersonalMatrixPremiumTests.setUp
    prepare=fixtures.PersonalMatrixPremiumTests.prepare
    url=fixtures.PersonalMatrixPremiumTests.url

    def page(self,**params):
        query=dict(type='Политики',subdivision='Д-Москва',period=['1','2','3','4','5'],currency='USD');query.update(params)
        return self.client.get(self.url('team'),query)

    def test_summary_cards_and_employee_metrics_use_same_values_and_conditions(self):
        self.prepare()
        for currency,fx in [('USD',D(1)),('RUB',D(90))]:
            page=self.page(currency=currency);self.assertEqual(page.status_code,200)
            display=page.context['presentation'];section=display['team_sections'][0]
            self.assertEqual(display['minimum_plan'],80*fx)
            self.assertEqual(display['total'],1250*fx)
            cards={c['code']:c for c in display['period_cards']}
            self.assertNotIn(POTENTIAL,[m['label'] for m in cards['1']['premium_fields']])
            self.assertIn(POTENTIAL,[m['label'] for m in cards['3']['premium_fields']])
            self.assertNotIn(POTENTIAL,[m['label'] for m in cards['5']['premium_fields']])
            employee=section['rows'][0]
            for cell in employee['shareholder_premium_cells']:
                if cell['code'] not in ('1','2','3','4'):continue
                card=cards['5' if cell['code']=='annual' else cell['code']]
                actual=[(m['label'],m['value']) for m in cell['metrics'] if not (cell['code']=='annual' and m['label']==POTENTIAL)]
                expected=[(m['label'],m['value']) for m in card['premium_fields'] if not (cell['code']=='annual' and m['label']==POTENTIAL)]
                self.assertEqual(actual,expected)
            self.assertNotContains(page,'Возможная премия')
            self.assertNotContains(page,'Возможные доплаты')
            self.assertContains(page,ACCRUED);self.assertContains(page,MINIMUM)

    def test_unpaid_quarter_without_year_keeps_potential_and_does_not_add_it(self):
        self.prepare();page=self.page(period=['3'])
        display=page.context['presentation'];employee=display['team_sections'][0]['rows'][0]
        metrics=employee['shareholder_premium_cells'][0]['metrics']
        self.assertEqual(next(m['value'] for m in metrics if m['label']==POTENTIAL),300)
        self.assertEqual(display['total'],0)
        self.assertEqual(display['minimum_plan'],16)
        self.assertContains(page,POTENTIAL)

    def test_excel_keeps_conditional_metrics_in_their_own_columns(self):
        self.prepare()
        source=self.run.chunks.get(dataset='report_pol')
        copies=[]
        for row in source.payload:
            row=deepcopy(row);row['АвторСделки']='Other'
            row['СуммаМотивацииUSDУчетПроцента']='0';row['СуммаМотивацииRURУчетПроцента']='0';copies.append(row)
        source.payload+=copies;source.save(update_fields=['payload'])
        gate=self.run.chunks.get(dataset='eligibility_pol');copy=deepcopy(gate.payload[0]);copy['АвторСделки']='Other';gate.payload.append(copy);gate.save(update_fields=['payload'])
        response=self.page(period=['1'],export='xlsx')
        self.assertEqual(response.status_code,200)
        book=load_workbook(BytesIO(b''.join(response.streaming_content)));self.addCleanup(book.close);response.close()
        rows=list(book['Политики'].values)
        header=next(row for row in rows if any(isinstance(v,str) and POTENTIAL in v for v in row))
        potential=next(i for i,v in enumerate(header) if v and POTENTIAL in str(v))
        accrued=next(i for i,v in enumerate(header) if v and ACCRUED in str(v))
        first=next(row for row in rows if len(row)>1 and row[1]=='Иванов')
        other=next(row for row in rows if len(row)>1 and row[1]=='Other')
        self.assertIsNone(first[potential]);self.assertEqual(first[accrued],100)
        self.assertEqual(other[potential],100);self.assertEqual(other[accrued],0)

    def test_summary_columns_show_calculated_catchup_without_double_counting_year(self):
        from .services.shareholder_original_rules import potential_total
        self.prepare()
        for currency,fx in [('USD',D(1)),('RUB',D(90))]:
            page=self.page(currency=currency)
            display=page.context['presentation'];section=display['team_sections'][0]
            for group,rows in [(section,section['rows'][0]['rows']),(section['rows'][0],section['rows'][0]['rows'])]:
                cells={c['code']:c for c in group['shareholder_premium_cells']}
                for key in ('quarters','annual','total'):
                    selected=[r for r in rows if key=='total' or key=='quarters' and r['code']!='5' or key=='annual' and r['code']=='5']
                    value=potential_total(selected)
                    metrics={m['label']:m['value'] for m in cells[key]['metrics']}
                    if value>0:self.assertEqual(metrics[POTENTIAL],value)
                self.assertEqual(next(m['value'] for m in cells['total']['metrics'] if m['label']==ACCRUED),1250*fx)
            total={m['label']:m['value'] for m in display['premium_fields']}
            self.assertEqual(total[POTENTIAL],potential_total(rows))

    def test_annual_column_contains_quarter_accrual_after_minimum_without_bonus_line(self):
        self.prepare()
        for currency,fx in [('USD',D(1)),('RUB',D(90))]:
            for periods in (['1','2','3','4','5'],['5']):
                display=self.page(currency=currency,period=periods).context['presentation']
                section=display['team_sections'][0]
                for group in (section,section['rows'][0]):
                    cell=next(c for c in group['shareholder_premium_cells'] if c['code']=='annual')
                    labels=[m['label'] for m in cell['metrics']]
                    self.assertEqual(labels[labels.index(MINIMUM)+1],'В годовую за кварталы')
                    self.assertNotIn(BONUS,labels)
                    value=next(m['value'] for m in cell['metrics'] if m['label']=='В годовую за кварталы')
                    self.assertEqual(value,250*fx)

    def test_summary_catchup_card_uses_potential_amount_and_agreed_caption(self):
        from django.template.loader import render_to_string
        self.prepare()
        response=self.page(period=['3'])
        display=response.context['presentation']
        self.assertEqual(display['potential_bonus'],300)
        html=render_to_string('admin_motivation/reports_next/_team_summary_current.html',{'presentation':display,'ledger':response.context['ledger'],'shareholder_original_rules':True})
        self.assertIn('+ к годовой при вып. плана',html)
        self.assertNotIn('Доплата к выплате',html)
        self.assertIn('300,00 USD',html)
        display['potential_bonus']=D(0)
        html=render_to_string('admin_motivation/reports_next/_team_summary_current.html',{'presentation':display,'ledger':response.context['ledger'],'shareholder_original_rules':True})
        self.assertNotIn('+ к годовой при вып. плана',html)
