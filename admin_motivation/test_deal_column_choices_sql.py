from datetime import date
from unittest.mock import patch
from django.db import connection
from django.db.models import JSONField
from django.test.utils import CaptureQueriesContext
from . import test_deal_column_filters as fixtures
from .services.report_read_models import rebuild,ready,write
from .services import shareholder_deals
from .services.deal_column_filters import choices
from .services.deal_presentation import COLUMNS


class SQLColumnRequestTests(fixtures.DealColumnRequestTests):
    def setUp(self):
        super().setUp()
        rebuild(self.run);self.run.refresh_from_db()

    def save(self,*args,**kwargs):
        super().save(*args,**kwargs)
        if ready(self.run):write(self.run.chunks.latest('pk'))

    def test_all_column_values_labels_and_other_filters_match_existing_reader(self):
        self.save([dict(self.row,Модель=model,ТипСкидки=discount,ДатаОтгрузки=shipped,
                        СуммаОтгрузокUSD=amount,ПроцентСкидки='12.5000',КоэфициентМотивации='0.012500')
                   for model,discount,shipped,amount in [('A','Премиум','2026-05-21','1.2000'),('a','премиум',None,'1.2'),('null',None,None,None),('', '', '2026-05-20T00:00:00','0'),('quoted " value','D',None,'-10')]],sequence=1)
        rows=list(shareholder_deals.records(self.run,'Политики'))
        for index in range(len(COLUMNS)):
            for extra in ('','&col_15=1.2','&col_3=2026-05-20','&col_10=null'):
                query=self.query('&_column_choices='+str(index)+extra)
                expected=choices(rows,query)
                response=self.client.get(self.url,query)
                self.assertEqual(response.status_code,200)
                self.assertEqual(response.json(),expected,(index,extra))
                self.assertEqual(response.headers['X-Report-Read-Layer'],'sql')

    def test_discount_menu_uses_one_scalar_query_without_json_decoding_or_report_build(self):
        self.save([dict(self.row,ТипСкидки='D'+str(i%5),Номер=str(i)) for i in range(1000)],sequence=1)
        query=self.query('&_column_choices=11')
        with patch.object(JSONField,'from_db_value',side_effect=AssertionError('No JSON payload decoding')),patch.object(shareholder_deals,'records',side_effect=AssertionError('No full deals')),CaptureQueriesContext(connection) as queries:
            data,filters=shareholder_deals.build(self.run,query)
        self.assertEqual(len(queries),1)
        self.assertIn('SELECT DISTINCT',queries[0]['sql'])
        self.assertIn('JSON_EXTRACT',queries[0]['sql'])
        self.assertEqual(len(data['column_choices']['options']),6)
        self.assertEqual(filters,[])

    def test_case_sensitive_text_empty_values_and_search_are_preserved(self):
        self.save([dict(self.row,Модель=name) for name in ('A','a','null',None,'')],sequence=1)
        for extra in ('&col_10=A','&col_10=a','&col_10=null','&col_10='):
            query=self.query('&_column_choices=6'+extra)
            rows=list(shareholder_deals.records(self.run,'Политики'))
            self.assertEqual(self.client.get(self.url,query).json(),choices(rows,query))

    def test_separate_modes_and_cutoff_match_regular_deal_reader(self):
        self.run.scenario='separate';self.run.save()
        self.save([dict(self.row,ТипСкидки='Separate Q2')],mode='separate')
        self.save([dict(self.row,ТипСкидки='Combined Q4',ДатаЗакрытияСделки='2026-11-01'),
                   dict(self.row,ТипСкидки='Future',ДатаЗакрытияСделки='2026-11-21')],sequence=1)
        self.save([dict(self.row,ТипСкидки='Wrong mode',ДатаЗакрытияСделки='2026-11-01')],mode='separate',sequence=1)
        query=self.query('&_column_choices=11')
        expected=choices(list(shareholder_deals.records(self.run,'Политики')),query)
        self.assertEqual(self.client.get(self.url,query).json(),expected)
        self.assertEqual(len(expected['options']),2)

    def test_sql_server_scalar_uses_bound_unicode_json_path(self):
        from types import SimpleNamespace
        from .models import ShareholderDealRead
        from .services.deal_column_choices_sql import JSONScalar
        query=ShareholderDealRead.objects.all().query
        compiler=query.get_compiler(connection=connection)
        expression=JSONScalar('ТипСкидки').resolve_expression(query)
        sql,params=expression.as_sql(compiler,SimpleNamespace(vendor='microsoft'))
        self.assertIn('JSON_VALUE(',sql)
        self.assertNotIn('ТипСкидки',sql)
        self.assertEqual(params,['$."ТипСкидки"'])


from . import test_shareholder_role_access as access_fixtures
from django.test import TestCase


class SQLColumnScopeTests(TestCase):
    setUp=access_fixtures.ShareholderRoleAccessTests.setUp
    login_role=access_fixtures.ShareholderRoleAccessTests.login_role
    url=access_fixtures.ShareholderRoleAccessTests.url

    def test_menu_keeps_role_author_branch_and_coefficient_kind_boundaries(self):
        from base.access import POLITICIAN
        from .models import ShareholderSnapshot
        from .test_shareholder_role_access import OWN,OTHER
        self.run.metadata['closed_deals_version']='closed-deals-v1';self.run.save()
        rows=[{'Подразделение':branch,'АвторСделки':author,'ТипКоэф':'Политики',
               'ДатаЗакрытияСделки':'2026-01-15','ТипСкидки':branch+'-'+author}
              for branch in self.branches for author in (OWN,OTHER)]
        ShareholderSnapshot.objects.create(calculation=self.run,dataset='deals_pol',mode='combined',sequence=0,payload=rows)
        rebuild(self.run)
        self.login_role(POLITICIAN)
        response=self.client.get(self.url('deals'),{'_column_choices':'11'})
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json()['options'],[{'value':'A-'+OWN,'label':'A-'+OWN}])
        for query in ({'author':OTHER},{'subdivision':'B'},{'type':'Продажи'}):
            self.assertEqual(self.client.get(self.url('deals'),{'_column_choices':'11',**query}).status_code,403)
