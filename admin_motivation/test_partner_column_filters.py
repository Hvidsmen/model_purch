import os
from io import BytesIO
from unittest import skipUnless
from django.test import TestCase
from openpyxl import load_workbook
from .test_shareholder_deals import ClosedDealsTests as Fixtures


class PartnerColumnTests(TestCase):
    setUp=Fixtures.setUp
    save=Fixtures.save
    query=Fixtures.query

    def prepare(self):
        self.run.chunks.all().delete()
        self.save([dict(self.row,Партнер='P%03d'%i,Номер=str(i)+'-'+str(n),СуммаОтгрузокUSD=str(i*n)) for i in range(1,66) for n in (1,2)])

    def get(self,extra=''):
        return self.client.get(self.url,self.query('&deal_view=partners'+extra))

    def test_numeric_group_sort_and_filter_before_pagination(self):
        self.prepare()
        response=self.get('&partner_col_sort=2&partner_col_dir=desc')
        data=response.context['data'];self.assertEqual(data['partner_count'],65)
        self.assertEqual(data['partner_groups'][0]['partner'],'P065')
        self.assertEqual(data['partner_groups'][0]['shipments'],195)
        self.assertEqual(len(data['partner_groups']),50)
        self.assertContains(response,'data-column-group="partner"',count=6)
        page=self.get('&partner_col_sort=2&partner_col_dir=desc&page=2')
        self.assertEqual(page.context['data']['partner_groups'][0]['partner'],'P015')
        filtered=self.get('&partner_col_2=195')
        self.assertEqual(filtered.context['data']['totals']['count'],2)
        self.assertEqual(filtered.context['data']['totals']['shipments'],195)
        self.assertEqual(filtered.context['data']['partner_count'],1)

    def test_choices_use_group_totals_search_and_ignore_own_filter(self):
        self.prepare()
        response=self.get('&_partner_column_choices=2&_column_search=195&partner_col_2=3')
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json()['options'],[dict(value='195',label='195')])
        response=self.get('&_partner_column_choices=0&partner_col_2=195')
        self.assertEqual(response.json()['options'],[dict(value='P065',label='P065')])
        self.assertEqual(self.get('&_partner_column_choices=99').status_code,400)

    def test_selected_partners_csv_excel_and_drilldown_are_consistent(self):
        self.prepare()
        extra='&partner_col_0=P001&partner_col_0=P065&partner_col_sort=2&partner_col_dir=desc'
        response=self.get(extra);data=response.context['data']
        self.assertEqual(data['totals']['count'],4)
        self.assertEqual(data['totals']['shipments'],198)
        self.assertEqual([g['partner'] for g in data['partner_groups']],['P065','P001'])
        details=self.client.get(self.url+data['partner_groups'][0]['details_url'])
        self.assertEqual(details.status_code,200)
        self.assertIn('P065',details.json()['html']);self.assertNotIn('>P001</td>',details.json()['html'])
        csv=self.get(extra+'&export=csv').content.decode('utf-8-sig').splitlines()
        self.assertEqual(len(csv),3);self.assertTrue(csv[1].startswith('P065;'))
        response=self.get(extra+'&export=xlsx')
        book=load_workbook(BytesIO(b''.join(response.streaming_content)));response.close()
        try:
            rows=list(book.worksheets[0].values)
            self.assertEqual(len(rows),5)
            self.assertEqual([r[5] for r in rows[1:]],['P065','P065','P001','P001'])
        finally:book.close()

    @skipUnless(os.environ.get('RUN_BROWSER_TESTS')=='1','Optional Chromium check')
    def test_browser_partner_menu(self):
        import json
        from urllib.parse import urlparse
        from django.contrib.staticfiles import finders
        from playwright.sync_api import sync_playwright
        self.prepare();html=self.get().content.decode()
        options=self.get('&_partner_column_choices=0').json()
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path='/usr/bin/chromium',args=['--no-sandbox'])
            page=browser.new_page(viewport=dict(width=1440,height=1000));errors=[]
            page.on('pageerror',lambda error:errors.append(str(error)))
            def serve(route):
                path=urlparse(route.request.url).path
                if path.startswith('/static/'):
                    file=finders.find(path[len('/static/'):])
                    route.fulfill(path=file) if file else route.fulfill(status=404)
                elif '_partner_column_choices=' in route.request.url:route.fulfill(body=json.dumps(options),content_type='application/json')
                else:route.fulfill(body=html,content_type='text/html')
            page.route('**/*',serve);page.goto('http://testserver'+self.url+'?'+self.query('&deal_view=partners').urlencode())
            page.locator('[data-column-group="partner"][data-deal-column="0"]').click()
            menu=page.get_by_role('dialog');menu.get_by_placeholder('Поиск значений').fill('P06')
            page.wait_for_function("document.querySelector('.deal-column-options input')!==null")
            menu.get_by_label('P065',exact=True).check()
            menu.get_by_label('P001',exact=True).check()
            menu.get_by_role('button',name='Применить фильтр',exact=True).click()
            page.wait_for_url('**partner_col_0=P065&partner_col_0=P001*')
            page.locator('[data-column-group="partner"][data-deal-column="2"]').click()
            page.get_by_role('button',name='По убыванию ↓',exact=True).click()
            page.wait_for_url('**partner_col_sort=2&partner_col_dir=desc*')
            self.assertIn('partner_col_0=P065',page.url)
            self.assertEqual(errors,[]);browser.close()
