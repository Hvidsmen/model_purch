from decimal import Decimal as D
from django.http import QueryDict
from django.test import TestCase,SimpleTestCase
from . import test_shareholder_original_rules as fixture
from .models import ShareholderSnapshot
from .services import department_slices as service
from .services.team_target_layout import layout


class DepartmentSliceTests(TestCase):
    setUp=fixture.OriginalSnapshotTests.setUp
    url=fixture.OriginalSnapshotTests.url

    def snapshot(self,name,tag='pol',mode='combined',plan=30,fact=10,brand='A',period='2 Квартал'):
        row={'Подразделение':'Д-Москва','Год':2026,'КварталМотивации':period,'ГруппаПлановПродаж':'5. HEAT','ГруппаТоваров':'G','Марка':brand,'Plan_':plan,'Fact_':fact}
        ShareholderSnapshot.objects.create(calculation=self.run,mode=mode,dataset='dept_'+name+'_'+tag,sequence=self.run.chunks.filter(dataset='dept_'+name+'_'+tag,mode=mode).count(),payload=[row])

    def read(self,query=''):
        return service.read(self.run,QueryDict(query),['2'],['Политики','Продажи'],[{'subdivision':'Д-Москва','period':'2 Квартал','code':'2'}])

    def test_slices_remain_separate_overlap_and_repeated_kinds_are_not_added(self):
        for name in ('dpp','heat'):
            self.snapshot(name);self.snapshot(name,tag='sales')
        rows=self.read()
        self.assertEqual([(r['kind'],r['plan'],r['fact']) for r in rows],[('Канал ДПП',D(30),D(10)),('Товары HEAT',D(30),D(10))])
        self.snapshot('dpp',plan=20,fact=5,brand='B');self.snapshot('dpp',tag='sales',plan=20,fact=5,brand='B')
        self.assertEqual(self.read()[0]['plan'],50)
        self.assertEqual(self.read('brand=A')[0]['plan'],30)
        self.assertEqual(self.read('brand=Missing')[0]['plan'],0)

    def test_sql_float_noise_does_not_hide_saved_slices_or_multiply_kinds(self):
        for name in ('dpp','heat'):
            self.snapshot(name,tag='pol',plan=2793320.7526048864,fact=2144628.3368895287)
            self.snapshot(name,tag='sales',plan=2793320.752604887,fact=2144628.336889529)
            self.snapshot(name,tag='dir',plan=2793320.752604886,fact=2144628.336889528)
        rows=service.read(self.run,QueryDict(''),['2'],['Политики','Продажи','Директора'],[{'subdivision':'Д-Москва','period':'2 Квартал','code':'2'}])
        for row in rows:
            self.assertEqual(row['plan'],D('2793320.7526048864'))
            self.assertEqual(row['fact'],D('2144628.3368895287'))
        self.assertIsNotNone(self.read()[0]['plan'])
        page=self.client.get(self.url('team'),{'period':'2','type':['Политики','Продажи','Директора'],'subdivision':'Д-Москва','currency':'USD'})
        slices=page.context['ledger']['department_slice_plan_fact']
        self.assertTrue(all(row['plan'] is not None and row['fact'] is not None for row in slices))

    def test_real_disagreement_and_unknown_data_remain_unknown(self):
        self.snapshot('dpp',tag='pol',plan=30,fact=10)
        self.snapshot('dpp',tag='sales',plan=30.01,fact=10)
        self.assertIsNone(self.read()[0]['plan'])
        from .services.department_slices import same_totals
        self.assertFalse(same_totals((D(0),D(0)),(None,None)))
        self.assertTrue(same_totals((D(0),D(0)),(D(0),D(0))))

    def test_missing_legacy_or_source_base_is_unknown_and_never_live(self):
        self.assertTrue(all(r['plan'] is None for r in self.read()))
        self.snapshot('dpp',plan=None,fact=None)
        self.assertIsNone(self.read('brand=Missing')[0]['plan'])

    def test_modes_and_scoped_reader_are_used(self):
        self.run.scenario='separate'
        self.snapshot('dpp',mode='combined',plan=999)
        self.snapshot('dpp',mode='separate',plan=20)
        self.assertEqual(self.read()[0]['plan'],20)
        from unittest.mock import patch
        with patch('admin_motivation.services.shareholder_scope.permits',return_value=False):
            self.assertIsNone(self.read()[0]['plan'])

    def test_team_report_shows_cards_after_existing_types_without_changing_premium(self):
        self.snapshot('dpp');self.snapshot('heat',plan=40,fact=20)
        page=self.client.get(self.url('team'),{'period':'2','type':'Политики','subdivision':'Д-Москва','currency':'USD'})
        self.assertEqual(page.status_code,200)
        self.assertEqual(page.context['ledger']['total'],D(200))
        cells=page.context['presentation']['team_target_rows'][0]['cells']
        self.assertEqual([c['label'] for c in cells][-2:],['Канал ДПП','Товары HEAT'])
        self.assertEqual(cells[-2]['cards'][0]['target']['remaining'],20)
        self.assertNotContains(page,'ДПП и HEAT — отдельные справочные срезы')
        from io import BytesIO
        from openpyxl import load_workbook
        export=self.client.get(self.url('team'),{'period':'2','type':'Политики','subdivision':'Д-Москва','export':'xlsx'})
        book=load_workbook(BytesIO(b''.join(export.streaming_content)));self.addCleanup(book.close);export.close()
        values=list(book['ДПП и HEAT'].values)
        self.assertEqual([(r[0],r[4],r[5]) for r in values[1:]],[('Канал ДПП',30,10),('Товары HEAT',40,20)])


class DepartmentSliceSQLTests(SimpleTestCase):
    def test_unknown_fourth_and_year_slices_merge_without_an_extra_layout_row(self):
        items=[dict(kind=kind,subdivision='A',year=2026,period=period,plan=None,fact=None,diagnostic=True)
            for kind in ('Канал ДПП','Товары HEAT') for period in ('1 Квартал','2 Квартал','3 Квартал','4 Квартал','Год')]
        targets=service.cards(items,cumulative=True)
        self.assertTrue(all(len(row['display_targets'])==4 for row in targets))
        self.assertTrue(all(row['display_targets'][-1]['label']=='IV квартал и годовая часть' for row in targets))
        result=layout({'team_sections':[],'department_slice_targets':targets})
        self.assertEqual(len(result),4)
        self.assertTrue(all(cell['cards'] for row in result for cell in row['cells']))

    def test_different_or_single_slice_periods_are_not_hidden(self):
        base=dict(kind='Канал ДПП',subdivision='A',year=2026,diagnostic=True)
        targets=service.cards([{**base,'period':'4 Квартал','plan':D(10),'fact':D(5)},
                               {**base,'period':'Год','plan':D(20),'fact':D(5)}],cumulative=True)
        self.assertEqual(len(targets[0]['display_targets']),2)
        targets=service.cards([{**base,'period':'Год','plan':None,'fact':None}],cumulative=True)
        self.assertEqual(targets[0]['display_targets'][0]['label'],'Год')

    def test_sql_keeps_real_first_quarter_plan_and_nonreplicated_sales_base(self):
        from .services.shareholder_original_rules import performance_sql
        for name in ('dpp','heat'):
            sql=performance_sql(service.snapshot_sql('SELECT * FROM #share_report',name))
            self.assertIn("LTRIM(RTRIM(pf.[ТипКоэф]))=N'Продажи'",sql)
            self.assertIn('SELECT DISTINCT [Подразделение],[Год],[КварталМотивации]',sql)
            self.assertIn('pf.[СуммаПланUSD]',sql)
            self.assertNotIn('CASE WHEN LOWER(c.[КварталМотивации])',sql)
            self.assertNotIn('pf.[Квартал]=4 OR pf.[Год]<>2026',sql)
            self.assertIn("N'ДПП'" if name=='dpp' else "N'HEAT'",sql)

    def test_numeric_sql_windows_overlap_and_duplicate_contexts(self):
        import sqlite3,re
        from .services.shareholder_original_rules import performance_sql
        connection=sqlite3.connect(':memory:');self.addCleanup(connection.close)
        connection.create_function('LOWER',1,lambda value:value.lower() if value is not None else None)
        connection.create_function('UPPER',1,lambda value:value.upper() if value is not None else None)
        connection.create_function('PATINDEX',2,lambda pattern,value:next((i+1 for i,c in enumerate(value) if c not in '0123456789. '),0))
        connection.execute('CREATE TABLE inputs ([Подразделение] TEXT,[Год] INT,[КварталМотивации] TEXT)')
        connection.executemany('INSERT INTO inputs VALUES (?,?,?)',[('A',2026,p) for p in ['1 Квартал','1 Квартал','2 Квартал','3 Квартал','4 Квартал','Год']])
        connection.execute('CREATE TABLE pf ([Подразделение] TEXT,[Год] INT,[Квартал] INT,[ТипКоэф] TEXT,[Канал] TEXT,[ГруппаПлановПродаж] TEXT,[ГруппаТоваров] TEXT,[Марка] TEXT,[СуммаПланUSD] NUMERIC,[СуммаОтгрузокUSD] NUMERIC)')
        for q,channel,group,plan,fact in [(1,'ДПП','5. HEAT',10,5),(2,'ДПП','1. RAC',20,15),(3,'Other','5. HEAT',30,20),(4,'Other','1. RAC',40,30)]:
            for kind in ('Продажи','Политики','Директора'):
                connection.execute('INSERT INTO pf VALUES (?,?,?,?,?,?,?,?,?,?)',('A',2026,q,kind,channel,group,'G','B',plan,fact))
        for name,expected in [('dpp',[10,30,0,30,30]),('heat',[10,10,30,40,40])]:
            sql=performance_sql(service.snapshot_sql('SELECT * FROM inputs',name)).replace('#share_plan_fact','pf')
            sql=re.sub(r"\bN'","'",sql)
            rows=connection.execute(sql).fetchall();totals={}
            for row in rows:totals[row[2]]=totals.get(row[2],0)+(row[-2] or 0)
            self.assertEqual([totals[p] for p in ['1 Квартал','2 Квартал','3 Квартал','4 Квартал','Год']],expected)
