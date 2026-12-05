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

    def test_tabs_keyboard_product_details_and_mobile_layout(self):
        from playwright.sync_api import sync_playwright,expect
        static=Path(settings.BASE_DIR)/'admin_motivation/static/admin_motivation'
        css='\n'.join((static/name).read_text() for name in ('reports.css','reports_next.css','reports_performance.css','shareholders.css','shareholder_today.css'))
        response=self.client.get(self.url('today'),{'author':'Иванов','type':'Политики','period':['1','5']})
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
                expect(page.locator('[aria-label="Период премии"] a')).to_have_count(6)
                expect(page.locator('[data-premium-period="4"]')).to_contain_text('4 квартал (1–4)')
                expect(page.get_by_role('tab',name='Мои результаты')).to_have_attribute('aria-selected','true')
                expect(page.locator('#today-fact')).to_be_visible()
                expect(page.locator('#today-fact')).not_to_contain_text('Прогноз при 100% плана')
                page.get_by_role('tab',name='Прогноз премии').click()
                expect(page.locator('#today-forecast')).to_be_visible()
                expect(page.locator('#today-fact')).to_be_hidden()
                page.get_by_role('tab',name='Прогноз премии').press('ArrowLeft')
                expect(page.locator('#today-fact')).to_be_visible()
                page.locator('.today-products>summary').click()
                expect(page.locator('.today-products')).to_have_attribute('open','')
                page.locator('.today-products>summary').click()
                for width in (1440,390):
                    page.set_viewport_size({'width':width,'height':1000})
                    self.assertTrue(page.locator('.today-shell').evaluate('el=>el.scrollWidth<=el.clientWidth+1'))
                    self.assertTrue(page.locator('#today-fact .nr-personal-cards').evaluate('el=>el.scrollWidth<=el.clientWidth+1'))
                    self.assertTrue(page.locator('#today-fact .nr-personal-cards>.nr-period').evaluate_all('els=>els.every(e=>e.getBoundingClientRect().right<=e.parentElement.getBoundingClientRect().right+1)'))
                    page.locator('.today-shell').screenshot(path=f'/workspace/shareholder-today-{width}.png')
                self.assertEqual(errors,[])
            finally:browser.close()
