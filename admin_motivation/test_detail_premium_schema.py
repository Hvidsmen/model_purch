import os
from unittest import skipUnless
from io import BytesIO
from decimal import Decimal as D
from django.test import TestCase
from openpyxl import load_workbook
from . import test_personal_matrix_premiums as fixtures
from .services.premium_field_rules import ACCRUED,MINIMUM,ANNUAL,POTENTIAL


class DetailPremiumSchemaTests(TestCase):
    setUp=fixtures.PersonalMatrixPremiumTests.setUp
    prepare=fixtures.PersonalMatrixPremiumTests.prepare
    url=fixtures.PersonalMatrixPremiumTests.url

    def page(self,**params):
        query=dict(author='Иванов',type='Политики',subdivision='Д-Москва',currency='USD');query.update(params)
        return self.client.get(self.url('detail'),query)

    def test_summary_and_product_tree_use_current_premiums_and_keep_paid_total(self):
        self.prepare()
        for currency,fx in [('USD',D(1)),('RUB',D(90))]:
            page=self.page(currency=currency);self.assertEqual(page.status_code,200)
            detail=page.context['data'];ledger=page.context['ledger']
            self.assertTrue(detail['premium_schema'])
            self.assertNotContains(page,'manager-division-execution')
            self.assertEqual(detail['detail_totals'][-1][17],ledger['total'])
            self.assertEqual(detail['detail_totals'][-1][13],80*fx)
            self.assertEqual(detail['detail_totals'][-1][19],250*fx)
            self.assertEqual(detail['detail_totals'][2][18],300*fx)
            self.assertEqual(detail['detail_totals'][0][18],None)
            self.assertEqual(detail['headers'][13]['label'],MINIMUM)
            self.assertEqual(detail['headers'][17]['label'],ACCRUED)
            self.assertNotContains(page,'Возможная премия')
            self.assertContains(page,MINIMUM);self.assertContains(page,POTENTIAL)
            def check(node):
                children=node['children']
                if children:
                    for i,block in enumerate(node['values']):
                        for index in (13,17,19):
                            if block[index] is not None:
                                self.assertEqual(sum((n['values'][i][index] or 0 for n in children),D(0)),block[index])
                    for child in children:check(child)
            for branch in detail['nodes']:check(branch)

    def test_excel_matches_current_schema_and_preserves_numbers(self):
        self.prepare()
        for table in ('summary','detail'):
            response=self.page(export='xlsx',table=table)
            self.assertEqual(response.status_code,200)
            book=load_workbook(BytesIO(b''.join(response.streaming_content)));response.close()
            try:
                sheet=book['Итого по мотивации' if table=='summary' else 'Расширенная мотивация']
                rows=list(sheet.values);headers=rows[1]
                self.assertFalse(any(str(row[0]).startswith('% выполнения') for row in rows))
                self.assertTrue(any(MINIMUM in str(h) for h in headers))
                self.assertTrue(any(ACCRUED in str(h) for h in headers))
                self.assertFalse(any('Возможная премия' in str(h) for h in headers))
                total_row=next(row for row in rows[2:] if row[0] in ('Итого','Итого по компании'))
                self.assertTrue(any(isinstance(v,(int,float)) and v==1250 for v in total_row))
            finally:book.close()

    def test_selected_periods_keep_annual_contributions_and_minimum_separate(self):
        self.prepare()
        for periods,minimum,annual in [(['5'],D(16),D(250)),(['1','3'],D(32),D(100))]:
            page=self.page(period=periods)
            detail=page.context['data']
            self.assertEqual(detail['detail_totals'][-1][13],minimum)
            self.assertEqual(detail['detail_totals'][-1][19],annual)
            self.assertEqual(detail['detail_totals'][-1][17],page.context['ledger']['total'])

    def test_execution_colours_follow_selected_periods_with_annual_total(self):
        self.prepare()
        self.run.configuration['payout_threshold_timeline'] = [
            {'date': '2026-01-01', 'threshold': '.9'},
            {'date': '2026-09-01', 'threshold': '.75'},
        ]
        self.run.save(update_fields=['configuration'])
        page = self.page(period=['1', '2'])
        self.assertEqual(page.context['data']['plan_thresholds'], [D('.8'), D('.9'), D('.75')])

    @skipUnless(os.environ.get('RUN_BROWSER_TESTS')=='1','Optional Chromium check')
    def test_browser_columns_disclosures_and_periods(self):
        from pathlib import Path
        from urllib.parse import urlparse,unquote
        from django.contrib.staticfiles import finders
        from playwright.sync_api import sync_playwright
        self.prepare()
        self.run.configuration['payout_threshold'] = '.9'
        self.run.save(update_fields=['configuration'])
        for chunk in self.run.chunks.filter(dataset__in=['report_pol', 'eligibility_pol']):
            for row in chunk.payload:
                row['VariationCalculate'] = 'Группа планов продаж'
                if chunk.dataset == 'report_pol':
                    fact = {'1 Квартал': '7103', '3 Квартал': '9000'}.get(row['КварталМотивации'], '8500')
                    row.update(СуммаПланUSDКвартал=10000, СуммаОтгрузокUSDКвартал=fact,
                               СуммаПланUSD=10000, СуммаОтгрузокUSD=fact, K0WeightedSum='1.5', K0Weight=100)
            chunk.save(update_fields=['payload'])
        html=self.page().content.decode()
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path='/usr/bin/chromium',args=['--no-sandbox'])
            page=browser.new_page(viewport=dict(width=1536,height=1000));errors=[]
            page.on('pageerror',lambda error:errors.append(str(error)))
            def serve(route):
                path=unquote(urlparse(route.request.url).path)
                if path=='/report.html':route.fulfill(body=html,content_type='text/html')
                elif path.startswith('/static/'):
                    file=finders.find(path[len('/static/'):])
                    if file:route.fulfill(path=file)
                    else:route.fulfill(status=404)
                else:route.fulfill(status=204)
            page.route('**/*',serve);page.goto('http://testserver/report.html')
            page.locator('#manager-detail-expand').click()
            self.assertTrue(page.locator('#manager-detail-nodes').get_by_text('Без отгрузок',exact=True).first.is_visible())
            # The total is server-rendered, product leaves are created on expansion.
            for row in (page.locator('#manager-detail-report > .report-total-row'),
                        page.locator('#manager-detail-nodes .native-division-leaf').filter(has_text='71,03%').first):
                period = row.locator('[data-manager-reveal="period-input"]')
                motivation = row.locator('[data-manager-reveal="motivation"]')
                self.assertEqual(period.first.inner_text(), '71,03%')
                self.assertEqual(period.first.evaluate('el => getComputedStyle(el).color'), 'rgb(200, 104, 116)')
                self.assertEqual(period.evaluate_all("els => els.map(el => el.parentElement.classList.contains('percent-low'))"),
                                 [True, True, False, True, True, True])
                self.assertEqual(motivation.evaluate_all("els => els.map(el => el.parentElement.classList.contains('percent-low'))"),
                                 [False, True, False, True, True, True])
                self.assertEqual(row.locator('[data-manager-extra].percent-low').count(), 0)
            missing = page.locator('#manager-detail-nodes .native-division-leaf').filter(has_text='Без отгрузок')
            self.assertTrue(missing.count())
            self.assertEqual(missing.locator('.percent-low, .percent-good').count(), 0)
            def alignment():
                return page.evaluate("""() => {
                  const root=document.querySelector('#manager-detail-report');
                  const visible=row=>[...row.children].filter(c=>getComputedStyle(c).display!='none' && !c.hidden).map(c=>c.getBoundingClientRect());
                  const headers=visible(root.querySelector('.report-column-header'));
                  const total=visible(root.querySelector('.report-total-row'));
                  return {count:headers.length, aligned:headers.length===total.length && headers.every((c,i)=>Math.abs(c.x-total[i].x)<1 && Math.abs(c.width-total[i].width)<1)};
                }""")
            self.assertEqual(alignment(),dict(count=37,aligned=True))
            page.locator('#manager-detail-extra').check()
            self.assertEqual(alignment(),dict(count=67,aligned=True))
            page.locator('[data-manager-period-toggle="0"]').uncheck()
            self.assertEqual(alignment(),dict(count=56,aligned=True))
            page.locator('.report-column-header [data-manager-reveal="motivation"]:visible').first.click()
            self.assertEqual(alignment(),dict(count=66,aligned=True))
            self.assertEqual(errors,[])
            browser.close()
