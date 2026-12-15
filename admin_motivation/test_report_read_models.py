from copy import deepcopy
from decimal import Decimal
from unittest.mock import patch
from django.test import TestCase,SimpleTestCase
from django.http import QueryDict
from django.db import connection
from django.test.utils import CaptureQueriesContext
from . import test_shareholders as fixtures
from . import test_shareholder_role_access as access_fixtures
from .services import shareholder_reports as reports
from .services.report_read_models import rebuild,ready,queryset,VERSION
from .services.report_basis import archive_inputs,performance
from .services.coefficient_totals import performance as original_performance
from .test_manager_detail import detail_rows


class ReportReadModelTests(TestCase):
    setUp=fixtures.SnapshotTests.setUp
    url=fixtures.SnapshotTests.url

    def test_all_financial_reports_keep_totals_and_do_not_decode_archive_chunks(self):
        query={'author':'Иванов','subdivision':'Д-Москва','type':'Политики','period':['1','5'],'currency':'USD'}
        kinds=('today','team','mine','detail','registry','executive')
        before={}
        for kind in kinds:
            response=self.client.get(self.url(kind),query)
            self.assertEqual(response.status_code,200)
            before[kind]=(response.context['ledger']['total'],response.context['presentation']['total'])
        rebuild(self.run);self.run.refresh_from_db();self.assertTrue(ready(self.run))
        for kind in kinds:
            with CaptureQueriesContext(connection) as queries:
                response=self.client.get(self.url(kind),query)
            self.assertEqual(response.status_code,200)
            self.assertEqual((response.context['ledger']['total'],response.context['presentation']['total']),before[kind])
            self.assertFalse(any('SELECT' in q['sql'] and '"admin_motivation_shareholdersnapshot"' in q['sql'] for q in queries),kind)
        self.assertEqual(self.client.get(self.url('today'),{**query,'export':'xlsx'}).status_code,200)

    def test_execution_is_limited_to_selected_period_without_losing_annual_history(self):
        query = QueryDict('type=Политики&period=2&currency=USD')
        chunk = self.run.chunks.get(dataset='report_pol')
        chunk.payload = [dict(chunk.payload[0], КварталМотивации=period)
                         for period in ('1 Квартал', '2 Квартал', '3 Квартал', '4 Квартал', 'Год')]
        chunk.save(update_fields=['payload'])
        before = reports.data_for(self.run, query)
        rebuild(self.run)
        self.run.refresh_from_db()
        from .services import report_read_models
        observed = {}
        original = report_read_models.records

        def track(run, dataset, *args, **kwargs):
            for mode, row in original(run, dataset, *args, **kwargs):
                observed.setdefault(dataset, set()).add(reports.period_code(row.get('КварталМотивации')))
                yield mode, row

        with patch.object(report_read_models, 'records', track):
            after = reports.data_for(self.run, query)
        self.assertEqual(observed['execution_pol'], {'2'})
        self.assertEqual(observed['report_pol'], set('12345'))
        self.assertEqual(before['rows'], after['rows'])
        self.assertEqual(before['plan_fact'], after['plan_fact'])

    def test_filter_dictionaries_use_distinct_columns_without_decoding_json(self):
        from django.db.models import JSONField
        from .services.how_calculated import employee_links
        expected=reports.options(self.run)
        from .models import ShareholderSnapshot
        ShareholderSnapshot.objects.create(calculation=self.run,mode='combined',dataset='forecast_plan_pol',sequence=0,payload=[{'Подразделение':'Д-Москва','АвторСделки':'Иванов','Квартал':1}]*20)
        rebuild(self.run);self.run.refresh_from_db()
        self.run.metadata.pop(reports.OPTIONS_KEY,None)
        with patch.object(JSONField,'from_db_value',side_effect=AssertionError('Facet must not decode JSON')):
            self.assertEqual(reports.options(self.run),expected)
            self.assertEqual(employee_links(self.run,['Политики']),{'Д-Москва':{'Политики':['Иванов']}})

    def test_index_rebuild_is_idempotent_and_preserves_source_payloads(self):
        before=list(self.run.chunks.filter(dataset='report_pol').values_list('payload',flat=True))
        rebuild(self.run);self.run.refresh_from_db()
        count=queryset(self.run,'report_pol').count()
        rebuild(self.run)
        self.assertEqual(queryset(self.run,'report_pol').count(),count)
        self.assertEqual(list(self.run.chunks.filter(dataset='report_pol').values_list('payload',flat=True)),before)

    def test_sql_selects_only_requested_employee_before_json_decode(self):
        chunk=self.run.chunks.get(dataset='report_pol')
        chunk.payload.extend({**r,'АвторСделки':'Чужой'} for r in deepcopy(chunk.payload));chunk.save()
        rebuild(self.run);self.run.refresh_from_db()
        rows=queryset(self.run,'report_pol',QueryDict('author=Иванов'))
        self.assertIn('author',str(rows.query))
        self.assertEqual({row['АвторСделки'] for row in rows.values_list('payload',flat=True)},{'Иванов'})
        with patch('admin_motivation.conns.connect_database',side_effect=AssertionError('No DWH on GET')):
            response=self.client.get(self.url('today'),{'author':'Иванов','type':'Политики','period':'1'})
            self.assertEqual(response.status_code,200)

    def test_large_company_decodes_only_selected_identity_and_rebuild_rolls_back(self):
        from django.db.models import JSONField
        from .services import report_read_models
        chunk=self.run.chunks.get(dataset='report_pol')
        original=deepcopy(chunk.payload)
        chunk.payload=[{**original[0],'АвторСделки':f'Employee {i}'} for i in range(2000)]+original
        chunk.save()
        query=QueryDict('author=Иванов')
        decoded=[];convert=JSONField.from_db_value
        def track(field,value,expression,db):
            result=convert(field,value,expression,db)
            if isinstance(result,list):decoded.extend(result)
            elif isinstance(result,dict):decoded.append(result)
            return result
        with patch.object(JSONField,'from_db_value',track):
            baseline=[r for r in reports.records(self.run,'report_pol') if r.get('АвторСделки')=='Иванов']
        self.assertGreaterEqual(len(decoded),2000)
        rebuild(self.run);self.run.refresh_from_db();decoded.clear()
        with patch.object(JSONField,'from_db_value',track):
            actual=list(reports.records(self.run,'report_pol',query=query))
        self.assertEqual(actual,baseline)
        self.assertEqual(len(decoded),len(original))
        count=queryset(self.run,'report_pol').count()
        with patch.object(report_read_models,'write',side_effect=RuntimeError('Interrupted')):
            with self.assertRaises(RuntimeError):rebuild(self.run)
        self.run.refresh_from_db()
        self.assertTrue(ready(self.run))
        self.assertEqual(queryset(self.run,'report_pol').count(),count)


class BasisParityTests(SimpleTestCase):
    def test_prepared_inputs_match_existing_execution_for_windows_and_missing_quarters(self):
        source=[]
        for code,label in [(1,'1 Квартал'),(2,'2 Квартал(1-2 кв)'),(3,'3 Квартал'),(4,'4 Квартал(1-4 кв)')]:
            source.extend(dict(row,КварталМотивации=label,СуммаПланUSDКвартал=100*code,СуммаОтгрузокUSDКвартал=80*code) for row in detail_rows()[:1])
        source.append({**source[0],'VariationCalculate':'Other'})
        for original in (False,True):
            for rows in (source,source[:-2],[dict(source[0],КварталМотивации='Год')]):
                inputs,_=archive_inputs(rows)
                self.assertEqual(performance(inputs,'Политики',['1','2','3','4','5'],original_rules=original),original_performance(rows,'Политики',['1','2','3','4','5'],original_rules=original))

    def test_sql_prepares_the_same_inputs_as_archived_grouped_rows(self):
        import sqlite3
        from .services.report_basis import queries
        from .services.manager_detail import DIMENSIONS,SUM_FIELDS,grouped_sql
        db=sqlite3.connect(':memory:');self.addCleanup(db.close)
        db.create_function('LOWER',1,lambda value:value.lower() if value is not None else None)
        fields=[*DIMENSIONS,'Год','КварталМотивации','VariationCalculate',*SUM_FIELDS,'K0','K1','K2','k3','k4','ТипКоэф']
        db.execute('CREATE TABLE saved_report('+','.join('['+f+']' for f in fields)+')')
        for label in ('1 Квартал','2 Квартал(1-2 кв)','3 Квартал','4 Квартал(1-4 кв)','Год'):
            for author,formula in [('Иванов','Подразделение'),('Иванов','Группа планов продаж'),('Петров','Подразделение')]:
                row={**detail_rows()[0],'КварталМотивации':label,'АвторСделки':author,'VariationCalculate':formula,'ТипКоэф':'Политики'}
                db.execute('INSERT INTO saved_report VALUES('+','.join('?' for _ in fields)+')',[float(row[f]) if isinstance(row.get(f),Decimal) else row.get(f) for f in fields])
        def fetch(sql):
            sql=sql.replace('#share_report','saved_report').replace("N'","'").replace("CAST(Code AS nvarchar(1))+' квартал'","CAST(Code AS nvarchar(1))||' квартал'")
            cursor=db.execute(sql)
            return [dict(zip([d[0] for d in cursor.description],row)) for row in cursor.fetchall()]
        native=fetch(grouped_sql('SELECT * FROM saved_report'))
        expected=archive_inputs(native)
        actual=tuple(fetch(sql) for sql in queries('Политики'))
        for left,right in zip(actual,expected):
            normalize=lambda rows:sorted([{**row,'Code':str(row['Code'])} if 'Code' in row else row for row in rows],key=lambda row:str(sorted(row.items())))
            self.assertEqual(normalize(left),normalize(right))


class IndexedScopeTests(TestCase):
    setUp=access_fixtures.ShareholderRoleAccessTests.setUp
    login_role=access_fixtures.ShareholderRoleAccessTests.login_role
    url=access_fixtures.ShareholderRoleAccessTests.url

    def test_author_scope_and_complete_execution_bases_survive_sql_filtering(self):
        from base.access import POLITICIAN
        self.login_role(POLITICIAN)
        query={'period':'1','currency':'RUB'}
        old=self.client.get(self.url('today'),query)
        amount=old.context['ledger']['total'];goals=deepcopy(old.context['today_department'])
        rebuild(self.run)
        response=self.client.get(self.url('today'),query)
        self.assertEqual(response.context['ledger']['total'],amount)
        self.assertEqual(response.context['today_department'],goals)
        self.assertNotContains(response,access_fixtures.OTHER)
        self.assertEqual(self.client.get(self.url('today'),{**query,'author':access_fixtures.OTHER}).status_code,403)


from . import test_shareholder_deals as deal_fixtures
from . import test_personal_partner_premiums as partner_fixtures
from . import test_sql_plan_forecast as forecast_fixtures


class IndexedDealsTests(deal_fixtures.ClosedDealsTests):
    def setUp(self):
        super().setUp()
        rebuild(self.run)
        self.run.refresh_from_db()

    def save(self,*args,**kwargs):
        super().save(*args,**kwargs)
        if ready(self.run):
            from .services.report_read_models import write
            write(self.run.chunks.latest('pk'))


class IndexedPartnersTests(partner_fixtures.PersonalPartnerTests):
    def prepare(self):
        super().prepare()
        rebuild(self.run)
        self.run.refresh_from_db()


class IndexedForecastTests(forecast_fixtures.SQLForecastReadTests):
    def test_materialized_forecast_and_minimum_match_archive_without_chunk_reads(self):
        from .services.plan_premium_forecast import load,load_minimum
        from .services.sql_plan_forecast import VERSION as FORECAST_VERSION
        self.run.metadata['forecast_materialized_version']=FORECAST_VERSION;self.run.save()
        chunk=self.run.chunks.get(dataset='forecast_plan_pol')
        chunk.payload=[{**r,'ForecastQuarterUSD':'20','ForecastAnnualUSD':'5','MinimumQuarterUSD':'8','MinimumAnnualUSD':'2','forecast_scope':'Товар'} for r in chunk.payload];chunk.save()
        query=QueryDict('currency=USD')
        before=(load(self.run,query,['1'],['Политики']),load_minimum(self.run,query,['1'],['Политики']))
        rebuild(self.run);self.run.refresh_from_db()
        with CaptureQueriesContext(connection) as queries:
            actual=(load(self.run,query,['1'],['Политики']),load_minimum(self.run,query,['1'],['Политики']))
        self.assertEqual(actual,before)
        self.assertFalse(any('SELECT' in q['sql'] and '"admin_motivation_shareholdersnapshot"' in q['sql'] for q in queries))


from . import test_deal_partners as deal_partner_fixtures


class IndexedDealPartnersTests(deal_partner_fixtures.FrozenPartnerTests):
    def setUp(self):
        super().setUp()
        rebuild(self.run)
        self.run.refresh_from_db()

    def save(self,*args,**kwargs):
        super().save(*args,**kwargs)
        if ready(self.run):
            from .services.report_read_models import write
            write(self.run.chunks.latest('pk'))

    def test_partner_drilldown_only_decodes_requested_partner_and_skips_facets(self):
        self.save([dict(self.row,Партнер='Other') for _ in range(100)],sequence=1)
        with CaptureQueriesContext(connection) as queries:
            response=self.client.get(self.url,self.query('&_partner_rows=1&_partner=%3DPartner'))
        self.assertEqual(response.status_code,200)
        self.assertNotIn('Other',response.json()['html'])
        statements=[q['sql'] for q in queries if 'shareholderdealread' in q['sql'] and q['sql'].startswith('SELECT')]
        self.assertEqual(len(statements),1)
        self.assertIn('partner',statements[0])
