from copy import deepcopy
from decimal import Decimal as D
from io import BytesIO
from django.core.paginator import Paginator
from django.http import QueryDict
from django.template.loader import render_to_string
from django.test import SimpleTestCase
from openpyxl import load_workbook
from .services.reports_next_presenter import present
from .test_quarter_totals import premium


def data(codes=('1','2','3','4','5'),unknown=False):
    rows=[];forecasts=[]
    for i,code in enumerate(codes,1):
        row=premium(code,'Политики',str(10*i),author='Person',branch='A')
        row.update(currency='USD',possible=D(20*i),annual_accrual=D(i) if code!='5' else None,potential_bonus=D(7) if code=='5' else D(3))
        row['bonus']=D(5) if code=='5' else D(0);row['total']=row['amount']+row['bonus'];rows.append(row)
        forecasts.append(dict(Подразделение='A',АвторСделки='Person',kind='Политики',code=code,
                              quarter=None if unknown else D(100*i) if code!='5' else D(0),annual=None if unknown else D(25*i),forecast_scope='Товар'))
    return dict(shareholder_forecast=True,plan_forecast_available=True,rows=rows,total=sum((r['total'] for r in rows),D(0)),kinds=['Политики'],currency='USD',plan_forecast_rows=forecasts)


class ShareholderTeamColumnsTests(SimpleTestCase):
    def display(self,ledger,codes='all'):
        display=present('team',ledger,ledger,codes)
        for section in display['team_sections']:section['page']=Paginator(section['rows'],50).page(1)
        return display
    def test_columns_and_metrics_reconcile_without_counting_accruals_or_potential_twice(self):
        ledger=data();saved=deepcopy(ledger);display=self.display(ledger)
        self.assertEqual([c['code'] for c in display['shareholder_premium_columns']],['1','2','3','4','quarters','annual','catchup','total'])
        section=display['team_sections'][0];cells=section['rows'][0]['shareholder_premium_cells']
        values=lambda code:[m['value'] for c in cells if c['code']==code for m in c['metrics']]
        self.assertEqual(values('1'),[D(10),D(1),D(20),D(100),D(25)])
        self.assertEqual(values('quarters'),[D(100),D(10),D(200),D(1000),D(250)])
        self.assertEqual(values('annual'),[D(50),D(100),D(125)])
        self.assertEqual(values('catchup'),[D(5),D(7)])
        self.assertEqual(values('total'),[D(155)])
        self.assertEqual(section['shareholder_premium_cells'],[{**c,'metrics':[{**m,'url':''} for m in c['metrics']]} for c in cells])
        self.assertEqual(ledger,saved)
    def test_selected_quarter_hides_other_periods_year_and_catchup(self):
        display=self.display(data(('2',)),['2'])
        self.assertEqual([c['code'] for c in display['shareholder_premium_columns']],['2','quarters','total'])
        html=render_to_string('admin_motivation/reports_next/_shareholder_employee_table.html',dict(presentation=display,section=display['team_sections'][0],ledger={'currency':'USD'},kind='team'))
        self.assertIn('Премия за 2 кв.',html);self.assertNotIn('Премия за 1 кв.',html)
        self.assertNotIn('data-premium-column="annual"',html);self.assertNotIn('data-premium-column="catchup"',html)
    def test_year_only_and_missing_forecasts_keep_unknown_values(self):
        display=self.display(data(('5',),True),['5'])
        self.assertEqual([c['code'] for c in display['shareholder_premium_columns']],['annual','catchup','total'])
        annual=display['team_sections'][0]['rows'][0]['shareholder_premium_cells'][0]
        self.assertIsNone(annual['metrics'][-1]['value'])
        self.assertNotEqual(annual['metrics'][0]['value'],display['total'])
    def test_footer_includes_all_pages(self):
        ledger=data(('1','5'));second=deepcopy(ledger['rows'])
        for row in second:row['author']='Second'
        ledger['rows']+=second;ledger['total']*=2
        ledger['plan_forecast_rows'] += [dict(row,АвторСделки='Second') for row in list(ledger['plan_forecast_rows'])]
        display=self.display(ledger);section=display['team_sections'][0]
        section['page']=Paginator(section['rows'],1).page(1)
        totals={c['code']:[m['value'] for m in c['metrics']] for c in section['shareholder_premium_cells']}
        self.assertEqual(totals['total'],[ledger['total']]);self.assertEqual(totals['1'][0],D(20))
    def test_excel_uses_same_numeric_metrics_and_preserves_quarter_filter(self):
        from .services.presentation_excel import workbook
        for codes in [('1','2','3','4','5'),('2',),('5',),('2','5')]:
            ledger=data(codes);query=QueryDict('',mutable=True);query.setlist('period',list(codes))
            display=self.display(ledger,list(codes))
            output=workbook('team',ledger,{},query);book=load_workbook(output);sheet=book['Политики']
            headers=[c.value for c in sheet[5]]
            expected=[m['value'] for c in display['team_sections'][0]['rows'][0]['shareholder_premium_cells'] for m in c['metrics']]
            self.assertEqual([c.value for c in sheet[6]][2:],expected)
            self.assertEqual([c.value for c in sheet[7]][2:],expected)
            self.assertEqual(any('Годовая премия ·' in h for h in headers),'5' in codes)
            self.assertEqual(any('Доплаты за кварталы ·' in h for h in headers),'5' in codes)
            self.assertTrue(all(c.data_type=='n' for c in sheet[6][2:]));book.close();output.close()
    def test_ordinary_report_does_not_receive_new_layout(self):
        ledger=data(('2',));ledger.pop('shareholder_forecast')
        self.assertNotIn('shareholder_premium_columns',self.display(ledger,['2']))
