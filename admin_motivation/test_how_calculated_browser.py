import os,re
from pathlib import Path
from unittest import skipUnless
from django.test import TestCase
from . import test_how_calculated as fixtures
from .test_plan_premium_forecast import plan


@skipUnless(os.environ.get('RUN_BROWSER_TESTS')=='1','Browser checks are opt-in')
class HowCalculatedBrowserTests(TestCase):
    setUp=fixtures.HowCalculatedTests.setUp
    set_plans=fixtures.HowCalculatedTests.set_plans
    url=fixtures.HowCalculatedTests.url

    def test_default_coefficients_top_five_and_discount_switch(self):
        from playwright.sync_api import sync_playwright,expect
        self.set_plans([plan(Марка=str(i),СуммаПланUSD=100*i) for i in range(1,8)])
        response=self.client.get(self.url(),{'subdivision':'A','type':'Политики','currency':'USD','author':'One'})
        discount=self.client.get(self.url(),{'subdivision':'A','type':'Политики','currency':'USD','author':'One','view':'discounts'})
        def html(response):return re.sub(r'<(?:link|script)\b[^>]*(?:href|src)=[^>]*>(?:</script>)?','',response.content.decode())
        css=Path(__file__).parent.joinpath('static/admin_motivation/reports_next.css').read_text()
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox'])
            try:
                page=browser.new_page(viewport={'width':1500,'height':1000})
                page.set_content(html(response));page.add_style_tag(content=css)
                expect(page.locator('.how-tabs [aria-current=page]')).to_have_text('Коэффициенты')
                expect(page.locator('tr.how-best')).to_have_count(5)
                page.locator('.how-table details').first.locator('summary').click()
                self.assertTrue(page.locator('.how-table details').first.evaluate('e=>e.open'))
                self.assertIn('author=One',page.locator('.how-tabs a').nth(1).get_attribute('href'))
                page.set_content(html(discount));page.add_style_tag(content=css)
                expect(page.locator('.how-tabs [aria-current=page]')).to_have_text('Скидки')
                expect(page.locator('.how-position')).to_have_count(7)
                expect(page.locator('.how-position').first.locator('tbody tr')).to_have_count(5)
                page.set_viewport_size({'width':390,'height':900})
                width,viewport=page.locator('.how-page').evaluate('e=>[e.scrollWidth,e.clientWidth]')
                self.assertLessEqual(width,viewport+2)
            finally:browser.close()
