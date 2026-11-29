from copy import deepcopy
from decimal import Decimal as D
from django.test import SimpleTestCase
from django.template.loader import render_to_string
from .services.manager_detail import manager_detail_report
from .services.extended_premium_forecast import enrich
from .test_manager_detail import detail_rows


class ExtendedForecastTests(SimpleTestCase):
    def data(self,prefixed=False):
        rows=[]
        for brand,possible in [('A',100),('B',50)]:
            row=deepcopy(detail_rows()[0]);row.update(КварталМотивации='2 Квартал',ТипКоэф='Политики',Марка=brand,Подразделение='Политики · A' if prefixed else 'A',СуммаМотивацииUSD=possible)
            rows.append(row)
        detail=manager_detail_report(rows)
        ledger=dict(currency='USD',sections=[{},{}] if prefixed else [{}],rows=[dict(subdivision='A',author='Иванов',kind='Политики',code='2',possible=D(150),annual_accrual=D(45))],coefficient_plan_fact=[dict(subdivision='A',kind='Политики',period='2 квартал',plan=D(200),fact=D(100))])
        ledger['plan_forecast_rows']=[{**r,'Подразделение':'A','kind':'Политики','code':'2','quarter':D(value),'annual':D(value)*D('.3'),'forecast_scope':'Товар'} for r,value in zip(rows,[200,100])]
        enrich(detail,ledger)
        return detail,ledger

    def test_all_levels_reconcile_and_existing_metrics_stay_intact(self):
        for prefixed in (False,True):
            detail,ledger=self.data(prefixed)
            self.assertEqual(len(detail['headers']),22)
            original=manager_detail_report(detail['_source_rows'])
            self.assertEqual([b[:20] for b in detail['detail_totals']],original['detail_totals'])
            self.assertEqual(detail['detail_totals'][0][-2:],[D(300),D(90)])
            node=detail['nodes'][0]
            while node.get('children'):
                self.assertEqual(node['values'][0][-2:],[D(300),D(90)])
                children=node['children']
                if len(children)>1:
                    self.assertEqual([c['values'][0][-2:] for c in children],[[D(200),D(60)],[D(100),D(30)]])
                    break
                node=children[0]
            self.assertEqual(detail['detail_totals'][0][13],D(150))

    def test_missing_base_produces_unknown_not_zero(self):
        detail,ledger=self.data()
        # Start with a fresh tree: enrichment is a single presentation pass.
        raw=detail['_source_rows'];detail=manager_detail_report(raw)
        ledger['plan_forecast_rows']=[]
        enrich(detail,ledger)
        self.assertEqual(detail['detail_totals'][0][-2:],[None,None])

    def test_render_and_excel_have_forecast_in_every_period_and_total(self):
        detail,_=self.data()
        html=render_to_string('admin_motivation/reports/manager_detail.html',dict(data=detail,new_report_terms=True))
        self.assertIn('data-metric-count="22"',html)
        self.assertIn('data-forecast-columns="2"',html)
        self.assertIn('--report-columns:8',html)
        from .services.report_excel import report_excel
        from openpyxl import load_workbook
        output=report_excel(detail,{},'detail');self.addCleanup(output.close)
        book=load_workbook(output);self.addCleanup(book.close)
        sheet=book['Расширенная мотивация']
        self.assertEqual(sheet.max_column,43)
        self.assertEqual(sheet.cell(3,21).value,300)
        self.assertEqual(sheet.cell(3,22).value,90)
        self.assertEqual(sheet.cell(3,42).value,300)
        self.assertEqual(sheet.cell(3,43).value,90)

    def test_individual_section_with_multiple_ledger_kinds_keeps_forecast(self):
        detail,ledger=self.data()
        raw=detail['_source_rows'];detail=manager_detail_report(raw)
        ledger['sections']=[{},{}]
        enrich(detail,ledger)
        self.assertEqual(detail['detail_totals'][0][-2:],[D(300),D(90)])

    def test_forecast_tree_indexes_authors_instead_of_rescanning_branch_per_person(self):
        from unittest.mock import patch
        from .services import extended_premium_forecast as module
        visits=[]
        class Field(str):
            def __hash__(self):
                visits.append(1)
                return str.__hash__(self)
        rows=[dict(Подразделение='A',АвторСделки='Person '+str(i),ТипКоэф='Политики',Год=2026,
                   КварталМотивации='2 Квартал',ГруппаПлановПродаж='RAC',ГруппаТоваров='Group',Марка='B') for i in range(500)]
        forecasts=[dict(r,kind='Политики',code='2',quarter=D(1),annual=D('.25')) for r in rows]
        nodes=[dict(label=r['АвторСделки'],level=1,children=[],values=[[0]*20,[0]*20]) for r in rows]
        detail=dict(_source_rows=rows,periods=['2 Квартал'],headers=[{} for _ in range(20)],detail_totals=[[0]*20,[0]*20],
                    nodes=[dict(label='A',level=0,children=nodes,values=[[0]*20,[0]*20])])
        with patch.object(module,'DIMENSIONS',[Field(k) for k in module.DIMENSIONS]):
            enrich(detail,dict(plan_forecast_rows=forecasts))
        self.assertLess(len(visits),20*len(rows))
        self.assertEqual(detail['detail_totals'][0][-2:],[D(500),D(125)])
        self.assertTrue(all(n['values'][0][-2:]==[D(1),D('.25')] for n in nodes))
