import os,re,json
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
        self.set_plans([plan(Марка=str(i),СуммаПланUSD=100*i) for i in range(1,31)])
        response=self.client.get(self.url(),{'subdivision':'A','type':'Политики','currency':'USD','author':'One'})
        detail_data=self.client.get(response.context['people'][0]['positions'][0]['detail_url']).json()
        discount=self.client.get(self.url(),{'subdivision':'A','type':'Политики','currency':'USD','author':'One','view':'discounts'})
        self.set_plans([plan(),plan(Подразделение='B',АвторСделки='Other')])
        empty=self.client.get(self.url())
        def html(response):return re.sub(r'<(?:link|script)\b[^>]*(?:href|src)=[^>]*>(?:</script>)?','',response.content.decode())
        css='\n'.join(Path(__file__).parent.joinpath('static/admin_motivation',name).read_text() for name in ('reports_next.css','shareholders.css'))
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox'])
            try:
                page=browser.new_page(viewport={'width':1500,'height':1000});detail_requests=[]
                def serve(route):
                    if '/details/' in route.request.url:
                        detail_requests.append(route.request.url)
                        route.fulfill(status=200,content_type='application/json',body=json.dumps(detail_data))
                    else:route.fulfill(status=200,content_type='text/html',body=html(empty))
                page.route('http://portal.test/**',serve)
                page.goto('http://portal.test/report/')
                page.set_content(html(empty))
                page.add_script_tag(path=str(Path(__file__).parent/'static/admin_motivation/how_employee_filters.js'))
                page.locator('[name=subdivision]').select_option('A')
                page.locator('[name=type]').select_option('Политики')
                expect(page.locator('[name=author] option')).to_have_text(['Выберите сотрудника','One'])
                page.locator('[name=author]').select_option('One')
                page.locator('[name=subdivision]').select_option('B')
                expect(page.locator('[name=author]')).to_have_value('')
                expect(page.locator('[name=author] option')).to_have_text(['Выберите сотрудника','Other'])
                page.set_content(html(response));page.add_style_tag(content=css)
                page.add_script_tag(path=str(Path(__file__).parent/'static/admin_motivation/how_calculated_header.js'))
                page.add_script_tag(path=str(Path(__file__).parent/'static/admin_motivation/coefficient_details.js'))
                self.assertEqual(page.locator('.how-person .nr-table-wrap').first.evaluate('e=>[e.scrollHeight,e.clientHeight]')[0],page.locator('.how-person .nr-table-wrap').first.evaluate('e=>e.clientHeight'))
                page.locator('.how-person .how-table').first.evaluate('e=>window.scrollTo(0,e.getBoundingClientRect().top+window.scrollY+100)')
                expect(page.locator('.how-floating')).to_be_visible()
                self.assertAlmostEqual(page.locator('.how-floating').evaluate('e=>e.getBoundingClientRect().top'),0,delta=1)
                source=page.locator('.how-person .how-table th').first.bounding_box()
                mirror=page.locator('.how-floating th').first.bounding_box()
                self.assertAlmostEqual(source['width'],mirror['width'],delta=1)
                page.evaluate('window.scrollTo(0,0)')
                expect(page.locator('.how-tabs [aria-current=page]')).to_have_text('Коэффициенты')
                expect(page.locator('tr.how-best')).to_have_count(5)
                page.locator('.how-table details').first.locator('summary').click()
                self.assertTrue(page.locator('.how-table details').first.evaluate('e=>e.open'))
                expect(page.locator('[data-coefficient-detail-content]').first).to_contain_text('Квартал')
                self.assertEqual(len(detail_requests),1)
                page.locator('.how-table details').first.locator('summary').click()
                page.locator('.how-table details').first.locator('summary').click()
                self.assertEqual(len(detail_requests),1)
                self.assertIn('author=One',page.locator('.how-tabs a').nth(1).get_attribute('href'))
                page.set_content(html(discount));page.add_style_tag(content=css)
                expect(page.locator('.how-tabs [aria-current=page]')).to_have_text('Скидки')
                expect(page.locator('.discount-segments h2')).to_have_text('Сегменты скидок')
                expect(page.locator('.how-person')).to_have_count(0)
                page.set_viewport_size({'width':390,'height':900})
                width,viewport=page.locator('.discount-segments').evaluate('e=>[e.scrollWidth,e.clientWidth]')
                self.assertLessEqual(width,viewport+2)
            finally:browser.close()
