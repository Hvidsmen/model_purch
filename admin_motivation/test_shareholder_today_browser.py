import importlib.util
import os
import re
from pathlib import Path
from unittest import skipUnless
from django.conf import settings
from django.test import TestCase
from . import test_shareholders as fixtures


@skipUnless(os.environ.get('RUN_BROWSER_TESTS')=='1' and importlib.util.find_spec('playwright'),'Browser checks are opt-in')
class TodayBrowserTests(TestCase):
    setUp=fixtures.SnapshotTests.setUp
    url=fixtures.SnapshotTests.url

    def test_matrix_is_immediate_and_period_navigation_preserves_filters(self):
        from urllib.parse import urlsplit, parse_qs
        from playwright.sync_api import sync_playwright,expect
        static=Path(settings.BASE_DIR)/'admin_motivation/static/admin_motivation'
        query={'author':'Иванов','type':'Политики','subdivision':'Д-Москва','currency':'RUB','period':'1'}
        pages={}
        for section in ('','forecast','products'):
            response=self.client.get(self.url('today'),{**query,**({'today_section':section} if section else {})})
            self.assertEqual(response.status_code,200)
            html=re.sub(r'<(?:link|script)\b[^>]*(?:href|src)=[^>]*>(?:</script>)?','',response.content.decode())
            pages[section]=html+'<script>'+(static/'shareholder_today.js').read_text()+'</script>'
        year = self.client.get(self.url('today'), {**query, 'period': '5'})
        pages['year'] = re.sub(r'<(?:link|script)\b[^>]*(?:href|src)=[^>]*>(?:</script>)?', '', year.content.decode())
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path=os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE') or None,headless=True)
            try:
                page=browser.new_page();requests=[]
                def route(request):
                    if request.request.resource_type != 'document':
                        request.abort();return
                    params=parse_qs(urlsplit(request.request.url).query)
                    requests.append(params)
                    request.fulfill(status=200,content_type='text/html',body=pages['year'] if params.get('period') == ['5'] else pages[params.get('today_section',[''])[0]])
                page.route('http://portal.test/**',route)
                page.goto('http://portal.test/today/')
                expect(page.locator('[data-today-report]')).to_have_attribute('data-today-loaded','no')
                with page.expect_navigation():
                    page.locator('[data-premium-period="2"]').click()
                self.assertEqual(set(requests[-1]['period']),{'1','2'})
                self.assertEqual(requests[-1]['author'],['Иванов'])
                self.assertIsNone(page.locator('.today-products').get_attribute('open'))
                expect(page.get_by_role('link',name='Открыть товарную матрицу')).to_have_count(0)
                count=len(requests)
                page.locator('.today-products>summary').click()
                expect(page.locator('.today-products')).to_have_attribute('open','')
                self.assertEqual(len(requests),count)
                page.locator('.today-products>summary').click()
                self.assertIsNone(page.locator('.today-products').get_attribute('open'))
                for code in ('5', '4'):
                    with page.expect_navigation():
                        page.locator(f'[data-premium-period="{code}"]').click()
                    self.assertEqual(requests[-1]['period'], [code])
                    self.assertEqual(requests[-1]['author'], ['Иванов'])
            finally:browser.close()

    def test_period_minimum_product_details_and_mobile_layout(self):
        from playwright.sync_api import sync_playwright,expect
        static=Path(settings.BASE_DIR)/'admin_motivation/static/admin_motivation'
        css='\n'.join((static/name).read_text() for name in ('../css/main.css','reports.css','reports_next.css','reports_performance.css','shareholders.css','shareholder_today.css'))
        from .models import ShareholderSnapshot
        from .test_plan_premium_forecast import plan, VERSION
        self.run.metadata['plan_forecast_version'] = VERSION
        self.run.save()
        ShareholderSnapshot.objects.create(calculation=self.run,mode='combined',dataset='forecast_plan_pol',
            sequence=0,payload=[plan(Подразделение='Д-Москва',АвторСделки='Иванов',СуммаПланUSD='100000000')])
        response=self.client.get(self.url('today'),{'author':'Иванов','type':'Политики','currency':'USD','period':['1','5'],'today_section':'forecast'})
        self.assertEqual(response.status_code,200)
        html=re.sub(r'<(?:link|script)\b[^>]*(?:href|src)=[^>]*>(?:</script>)?','',response.content.decode())
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path=os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE') or None,headless=True)
            try:
                page=browser.new_page(viewport={'width':1440,'height':1000});errors=[]
                page.on('pageerror',lambda error:errors.append(str(error)))
                page.set_content(html)
                feature=page.locator('.sh-page').evaluate('el=>el.outerHTML')
                page.set_content('<style>body{margin:20px;background:#f5f6fa;font:14px system-ui,sans-serif;color:#243650}*{box-sizing:border-box}a{color:#7560be}'+css+'</style>'+'<div class="content-wrapper">'+feature+'</div>')
                page.add_script_tag(content=(static/'shareholder_today.js').read_text())
                card = page.locator('.today-catchup')
                panel = page.locator('#today-plan-details')
                expect(panel).to_be_hidden()
                card.hover()
                expect(panel).to_be_visible()
                self.assertLessEqual(panel.bounding_box()['x'] + panel.bounding_box()['width'], card.bounding_box()['x'])
                expect(panel.locator('section')).to_have_count(2)
                for section in panel.locator('section').all():
                    expect(section.locator('.today-execution > div').last).to_contain_text('До 100% плана сотрудника')
                    expect(section.locator('thead th').last).to_have_text('+ к годовой премии, USD')
                    expect(section.locator('tbody td:last-child')).to_have_count(4)
                    expect(section.locator('tbody th')).to_have_text(['RAC','VRF','PROF','Остальное'])
                    other = section.locator('tbody tr').last
                    expect(other.locator('td')).to_have_count(1)
                    expect(other.locator('td')).to_have_attribute('data-label', '+ к годовой премии, USD')
                for label in panel.locator('tbody th').all():
                    expect(label).to_be_visible()
                    expect(label).to_have_css('color', 'rgb(85, 66, 126)')
                panel.hover()
                page.keyboard.press('Escape')
                expect(panel).to_be_hidden()
                card.press('Enter')
                expect(panel).to_be_visible()
                panel.locator('button').click()
                expect(panel).to_be_hidden()
                expect(page.locator('.today-minimum').first).to_be_visible()
                for tag in ('span', 'b', 'small'):
                    expect(page.locator('.today-minimum').first.locator(tag)).to_have_css('color', 'rgb(146, 146, 146)')
                expect(page.locator('.today-minimum').first).to_contain_text('Квартальная часть')
                expect(page.locator('.today-minimum').last).to_contain_text('Годовая часть · 20%')
                expect(page.locator('.today-minimum').last).to_contain_text('200 000,00 USD')
                expect(page.locator('.today-minimum').first).to_contain_text('Мин. премия при 100% плана')
                if page.locator('.today-products').get_attribute('open') is not None:
                    page.locator('.today-products>summary').click()
                expect(page.locator('[data-today-period-details] .nr-card-grid')).to_be_hidden()
                page.locator('[data-today-period-details]>summary').click()
                expect(page.locator('[data-today-period-details] .nr-card-grid')).to_be_visible()
                cards = page.locator('[data-today-period-details] .nr-personal-cards > .nr-period')
                self.assertGreaterEqual(cards.count(), 2)
                for period_card in cards.all():
                    lines = period_card.locator(':scope > .nr-plan-minimum, :scope > .nr-plan-minimum + .nr-period-line')
                    expect(lines.first.locator('em')).to_have_text('100% плана')
                    expect(lines.first.locator('em')).to_have_css('color', 'rgb(64, 64, 64)')
                    expect(lines.nth(1)).to_contain_text('Начислено до распределения')
                expect(page.locator('[data-today-average-rates] .today-rate-card')).to_have_count(sum(len(g['rows']) for g in response.context['today_average_rates']))
                expect(page.locator('[data-today-average-rates]')).to_contain_text('RAC')
                premiums = page.locator('[data-today-average-rates] .today-rate-premium')
                expect(premiums).to_have_count(5)
                expect(premiums.first).to_be_visible()
                expect(premiums.first).to_contain_text('180,00 USD')
                expect(page.locator('.today-money-grid>article')).to_have_count(4)
                expect(page.locator('.today-money-grid')).to_contain_text('За всё время')
                expect(page.locator('[aria-label="Периоды премии"] a')).to_have_count(5)
                expect(page.locator('[data-premium-period="4"]')).to_contain_text('4 квартал (1–4)')
                expect(page.locator('#today-fact')).to_be_visible()
                expect(page.locator('#today-fact')).not_to_contain_text('Прогноз при 100% плана')
                expect(page.locator('#today-forecast')).to_have_count(0)
                page.locator('.today-products>summary').click()
                expect(page.locator('.today-products')).to_have_attribute('open','')
                page.locator('.today-products>summary').click()
                for width in (1440,390):
                    page.set_viewport_size({'width':width,'height':1000})
                    values = page.locator('[data-plan-reference]').first
                    cells = values.locator('span')
                    expect(cells).to_have_count(3)
                    expect(cells.nth(1)).to_contain_text('80% плана')
                    self.assertTrue(values.evaluate('el => el.scrollWidth <= el.clientWidth + 1'))
                    plan, reference, fact = [cell.bounding_box() for cell in cells.all()]
                    axis, size = ('x', 'width') if width == 1440 else ('y', 'height')
                    self.assertLessEqual(plan[axis] + plan[size], reference[axis])
                    self.assertLessEqual(reference[axis] + reference[size], fact[axis])
                    plans = page.locator('.today-plan-grid').last.bounding_box()
                    premium = page.locator('.today-money-grid').bounding_box()
                    self.assertLessEqual(plans['y'] + plans['height'], premium['y'])
                    self.assertTrue(page.locator('.today-shell').evaluate('el=>el.scrollWidth<=el.clientWidth+1'))
                    self.assertTrue(page.locator('#today-fact .nr-personal-cards').evaluate('el=>el.scrollWidth<=el.clientWidth+1'))
                    self.assertTrue(page.locator('#today-fact .nr-personal-cards>.nr-period').evaluate_all('els=>els.every(e=>e.getBoundingClientRect().right<=e.parentElement.getBoundingClientRect().right+1)'))
                    if width == 390:
                        card.click()
                        expect(panel).to_be_visible()
                        self.assertTrue(panel.evaluate('el=>el.scrollWidth<=el.clientWidth+1 && el.getBoundingClientRect().right<=innerWidth'))
                        panel.locator('button').click()
                    page.locator('.today-shell').screenshot(path=f'/workspace/shareholder-today-{width}.png')
                self.assertEqual(errors,[])
            finally:browser.close()
