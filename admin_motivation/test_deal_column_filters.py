import os
from unittest import skipUnless
from io import BytesIO
from datetime import date
from decimal import Decimal as D
from django.test import TestCase,SimpleTestCase
from django.http import QueryDict
from openpyxl import load_workbook
from .test_shareholder_deals import ClosedDealsTests as Fixtures
from .services.deal_column_filters import apply,choices


class ColumnOrderingTests(SimpleTestCase):
    def test_numeric_date_and_missing_sort_with_exact_multiselect(self):
        rows=[{'СуммаОтгрузокUSD':D('100'),'ДатаЗакрытияСделки':date(2026,1,1)},
              {'СуммаОтгрузокUSD':D('-10'),'ДатаЗакрытияСделки':date(2026,5,1)},
              {'СуммаОтгрузокUSD':D('0'),'ДатаЗакрытияСделки':date(2026,3,1)},
              {'СуммаОтгрузокUSD':None,'ДатаЗакрытияСделки':date(2026,2,1)}]
        ordered=apply(rows,QueryDict('col_sort=15&col_dir=desc'))
        self.assertEqual([r['СуммаОтгрузокUSD'] for r in ordered],[D(100),D(0),D(-10),None])
        self.assertEqual(len(apply(rows,QueryDict('col_15=100&col_15=0'))),2)
        self.assertEqual(len(apply(rows,QueryDict('col_15='))),1)
        self.assertEqual(apply(rows,QueryDict('col_sort=3&col_dir=desc'))[0]['ДатаЗакрытияСделки'],date(2026,5,1))

    def test_facets_exclude_own_filter_keep_other_filters_and_limit_search(self):
        rows=[{'Партнер':'Partner '+str(i),'Модель':'A' if i%2 else 'B'} for i in range(250)]
        data=choices(rows,QueryDict('_column_choices=5&col_5=Partner+1&col_10=A&_column_search=PARTNER'))
        self.assertTrue(data['more']);self.assertEqual(len(data['options']),100)
        found=choices(rows,QueryDict('_column_choices=5&col_10=A&_column_search=249'))
        self.assertEqual(found['options'],[dict(value='Partner 249',label='Partner 249')])


class DealColumnRequestTests(TestCase):
    setUp=Fixtures.setUp
    save=Fixtures.save
    query=Fixtures.query

    def test_whole_snapshot_sort_paging_filter_totals_and_exports(self):
        self.run.chunks.all().delete()
        self.save([dict(self.row,Номер=str(i),Модель='A' if i%2 else 'B',СуммаОтгрузокUSD=str(i)) for i in range(1,121)])
        query=self.query('&col_sort=15&col_dir=desc&col_10=A').copy()
        response=self.client.get(self.url,query);self.assertEqual(response.status_code,200)
        data=response.context['data'];self.assertEqual(data['totals']['count'],60)
        self.assertEqual(data['details'][0]['СуммаОтгрузокUSD'],119)
        self.assertEqual(data['totals']['shipments'],D(3600))
        self.assertContains(response,'data-deal-column="15"')
        query['page']='2';second=self.client.get(self.url,query)
        self.assertEqual(len(second.context['data']['details']),10)
        query['export']='csv';csv=self.client.get(self.url,query)
        self.assertEqual(len(csv.content.decode('utf-8-sig').splitlines()),11)
        query['export']='xlsx';excel=self.client.get(self.url,query)
        book=load_workbook(BytesIO(b''.join(excel.streaming_content)));excel.close()
        try:
            rows=list(book.worksheets[0].values)
            self.assertEqual(len(rows),61)
            self.assertEqual(rows[1][15],119)
        finally:book.close()

    def test_choices_cannot_reveal_rows_denied_by_snapshot_scope(self):
        from unittest.mock import patch
        with patch('admin_motivation.services.shareholder_scope.permits',return_value=False):
            response=self.client.get(self.url,self.query('&_column_choices=6'))
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json()['options'],[])

    def test_choices_search_multiselect_and_invalid_sort(self):
        query=self.query('&_column_choices=6&_column_search=24')
        response=self.client.get(self.url,query)
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json()['options'],[dict(value='124',label='124')])
        query=self.query('&col_6=123&col_6=124&col_sort=6&col_dir=desc')
        response=self.client.get(self.url,query)
        self.assertEqual(response.context['data']['totals']['count'],2)
        self.assertEqual(response.context['data']['details'][0]['Номер'],'124')
        response=self.client.get(self.url,self.query('&_column_choices=999'))
        self.assertEqual(response.status_code,400)
        response=self.client.get(self.url,self.query('&col_sort=999'))
        self.assertEqual(response.status_code,200);self.assertTrue(response.context['errors'])

    @skipUnless(os.environ.get('RUN_BROWSER_TESTS')=='1','Optional Chromium check')
    def test_browser_search_multiselect_apply_and_sort(self):
        import json
        from urllib.parse import urlparse
        from django.contrib.staticfiles import finders
        from playwright.sync_api import sync_playwright
        html=self.client.get(self.url,self.query()).content.decode()
        options=self.client.get(self.url,self.query('&_column_choices=6')).json()
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path='/usr/bin/chromium',args=['--no-sandbox'])
            page=browser.new_page(viewport=dict(width=1440,height=1000));errors=[]
            page.on('pageerror',lambda error:errors.append(str(error)))
            def serve(route):
                path=urlparse(route.request.url).path
                if path.startswith('/static/'):
                    file=finders.find(path[len('/static/'):])
                    route.fulfill(path=file) if file else route.fulfill(status=404)
                elif '_column_choices=' in route.request.url:route.fulfill(body=json.dumps(options),content_type='application/json')
                else:route.fulfill(body=html,content_type='text/html')
            page.route('**/*',serve);page.goto('http://testserver'+self.url+'?'+self.query().urlencode())
            page.locator('[data-deal-column="6"]').click()
            menu=page.get_by_role('dialog');menu.get_by_placeholder('Поиск значений').fill('12')
            page.wait_for_function("document.querySelector('.deal-column-options input')!==null")
            menu.get_by_role('button',name='Снять выбор',exact=True).click()
            menu.get_by_label('124',exact=True).check()
            menu.get_by_role('button',name='Применить фильтр',exact=True).click()
            page.wait_for_url('**col_6=124*')
            page.locator('[data-deal-column="15"]').click()
            page.get_by_role('button',name='По убыванию ↓',exact=True).click()
            page.wait_for_url('**col_sort=15&col_dir=desc*')
            self.assertIn('col_6=124',page.url);self.assertEqual(errors,[])
            browser.close()
