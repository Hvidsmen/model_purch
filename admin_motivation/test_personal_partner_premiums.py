from decimal import Decimal
from io import BytesIO
from openpyxl import load_workbook
from django.test import TestCase
from . import test_shareholders as fixtures
from .models import ShareholderSnapshot
from .services.partner_premium_sql import VERSION


class PersonalPartnerTests(TestCase):
    setUp=fixtures.SnapshotTests.setUp
    url=fixtures.SnapshotTests.url

    def prepare(self):
        self.run.metadata['partner_premium_version']=VERSION;self.run.save()
        rows=[]
        for name,usd,annual in [('Партнёр A',54,15),('Партнёр B',36,10)]:
            rows.append({'Подразделение':'Д-Москва','АвторСделки':'Иванов','Год':2026,'ТипКоэф':'Политики',
                'VariationCalculate':'Подразделение','ГруппаПлановПродаж':'1. RAC','ГруппаТоваров':'Кондиционеры','Марка':'Brand','Модель':'Товар A',
                'Партнер':name,'КварталМотивации':'1 Квартал','Code':1,'ОЗСUSD':100,
                'СуммаМотивацииUSDУчетПроцента':usd,'СуммаМотивацииRURУчетПроцента':usd*100,
                'Остаток':0,'ОстатокRUR':0,'AnnualUSD':annual,'AnnualRUB':annual*100})
        rows.append({**rows[0],'АвторСделки':'Другой','Партнер':'Не показывать','СуммаМотивацииUSDУчетПроцента':99999})
        ShareholderSnapshot.objects.create(calculation=self.run,mode='combined',dataset='partners_pol',sequence=0,payload=rows)

    def query(self,**values):
        return {'author':'Иванов','type':'Политики','subdivision':'Д-Москва','period':'1','currency':'USD','today_section':'products','product_view':'partners',**values}

    def test_hierarchy_filters_and_totals_match_main_premium(self):
        self.prepare()
        response=self.client.get(self.url('today'),self.query())
        self.assertEqual(response.status_code,200)
        data=response.context['partner_premiums']
        self.assertEqual(data['totals']['earned'],response.context['presentation']['total'])
        self.assertEqual(data['totals']['earned'],Decimal(90))
        self.assertEqual(data['rows'][0]['children'][0]['label'],'RAC')
        self.assertEqual(data['rows'][0]['children'][0]['children'][0]['label'],'Товар A')
        self.assertContains(response,'По партнёрам')
        self.assertContains(response,'Партнёр A')
        self.assertNotContains(response,'Не показывать')
        self.assertFalse(response.context['today_forecast_ready'])
        self.assertFalse(any(s['data']['nodes'] for s in response.context['ledger']['sections']))
        filtered=self.client.get(self.url('today'),self.query(partner_search='Партнёр A'))
        self.assertEqual(filtered.context['partner_premiums']['count'],1)
        self.assertEqual(filtered.context['partner_premiums']['totals']['earned'],Decimal(54))

    def test_partner_export_uses_same_rows_and_old_snapshots_require_new_run(self):
        old=self.client.get(self.url('today'),self.query())
        self.assertContains(old,'Выполните новый основной расчёт премии')
        self.prepare()
        response=self.client.get(self.url('today'),self.query(export='xlsx'))
        self.assertEqual(response.status_code,200)
        book=load_workbook(BytesIO(b''.join(response.streaming_content)));self.addCleanup(book.close)
        values=list(book['Отчёт'].values)
        # Metadata precedes the table; row matching is independent of its size.
        entries=[row for row in values if len(row)>10 and row[3] in ('Партнёр A','Партнёр B')]
        self.assertEqual(len(entries),2)
        self.assertEqual(sum(Decimal(str(row[10])) for row in entries),Decimal(90))
        self.assertEqual(self.client.get(self.url('today'),self.query(product_view='unknown')).status_code,400)


class PartnerRoleAccessTests(TestCase):
    from . import test_shareholder_role_access as access_fixtures
    setUp=access_fixtures.ShareholderRoleAccessTests.setUp
    login_role=access_fixtures.ShareholderRoleAccessTests.login_role
    url=access_fixtures.ShareholderRoleAccessTests.url

    def test_partner_html_and_export_keep_person_and_branch_permissions(self):
        from base.access import POLITICIAN
        self.run.metadata['partner_premium_version']=VERSION;self.run.save()
        rows=[]
        for branch in ('A','B'):
            for author in (self.access_fixtures.OWN,self.access_fixtures.OTHER):
                rows.append({'Подразделение':branch,'АвторСделки':author,'ТипКоэф':'Политики','Год':2026,'Code':1,'КварталМотивации':'1 Квартал','ГруппаПлановПродаж':'1. RAC','ГруппаТоваров':'G','Марка':'B','Модель':'M',
                    'Партнер':'Доступный' if branch=='A' and author==self.access_fixtures.OWN else 'Закрытый партнёр','ОЗСUSD':10,
                    'СуммаМотивацииUSDУчетПроцента':1,'СуммаМотивацииRURУчетПроцента':100,'Остаток':0,'ОстатокRUR':0,'AnnualUSD':.2,'AnnualRUB':20})
        ShareholderSnapshot.objects.create(calculation=self.run,mode='combined',dataset='partners_pol',sequence=0,payload=rows)
        self.login_role(POLITICIAN)
        query={'period':'1','today_section':'products','product_view':'partners'}
        response=self.client.get(self.url('today'),query)
        self.assertEqual(response.status_code,200)
        self.assertContains(response,'Доступный')
        self.assertNotContains(response,'Закрытый партнёр')
        self.assertEqual(response.context['partner_premiums']['count'],1)
        self.assertEqual(self.client.get(self.url('today'),{**query,'author':self.access_fixtures.OTHER}).status_code,403)
        response=self.client.get(self.url('today'),{**query,'export':'xlsx'})
        book=load_workbook(BytesIO(b''.join(response.streaming_content)));self.addCleanup(book.close)
        text=' '.join(str(v) for row in book['Отчёт'].values for v in row)
        self.assertNotIn('Закрытый партнёр',text)
