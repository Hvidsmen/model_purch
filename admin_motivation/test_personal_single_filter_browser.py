import os,re
from pathlib import Path
from unittest import skipUnless
from django.test import TestCase
from . import test_shareholder_author_filter as fixtures


@skipUnless(os.environ.get('RUN_BROWSER_TESTS')=='1','Browser checks are opt-in')
class PersonalSingleFilterBrowserTests(TestCase):
    setUp=fixtures.ShareholderAuthorFilterTests.setUp
    url=fixtures.ShareholderAuthorFilterTests.url

    def test_native_single_pickers_are_required_and_branch_change_clears_stale_employee(self):
        from playwright.sync_api import sync_playwright,expect
        response=self.client.get(self.url('mine'),{'subdivision':'Д-Питер','author':'Питерский сотрудник','type':'Политики','period':'1'})
        self.assertEqual(response.status_code,200)
        html=re.sub(r'<(?:link|script)\b[^>]*(?:href|src)=[^>]*>(?:</script>)?','',response.content.decode())
        js=Path(__file__).parent.joinpath('static/admin_motivation/shareholder_author_filter.js').read_text()
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox'])
            try:
                page=browser.new_page(viewport={'width':1440,'height':900})
                page.set_content(html);page.add_script_tag(content=js)
                for field in ('author','type','subdivision'):
                    picker=page.locator('select[name="'+field+'"]')
                    expect(picker).to_have_count(1)
                    self.assertTrue(picker.evaluate('e=>e.required && !e.multiple'))
                expect(page.locator('select[name=author]')).to_have_value('Питерский сотрудник')
                page.locator('select[name=subdivision]').select_option('Д-Москва')
                expect(page.locator('select[name=author]')).to_have_value('')
                self.assertFalse(page.locator('#native-report-filters').evaluate('e=>e.checkValidity()'))
                page.locator('select[name=author]').select_option('Иванов')
                self.assertTrue(page.locator('#native-report-filters').evaluate('e=>e.checkValidity()'))
            finally:browser.close()
