import importlib.util
import os
import re
from pathlib import Path
from unittest import skipUnless
from django.conf import settings
from django.test import TestCase
from . import test_personal_partner_premiums as fixtures


@skipUnless(os.environ.get('RUN_BROWSER_TESTS')=='1' and importlib.util.find_spec('playwright'),'Optional Chromium check')
class PartnerBrowserTests(TestCase):
    setUp=fixtures.PersonalPartnerTests.setUp
    prepare=fixtures.PersonalPartnerTests.prepare
    query=fixtures.PersonalPartnerTests.query
    url=fixtures.PersonalPartnerTests.url

    def test_switch_hierarchy_and_mobile_width(self):
        from playwright.sync_api import sync_playwright,expect
        self.prepare()
        response=self.client.get(self.url('today'),self.query())
        self.assertEqual(response.status_code,200)
        static=Path(settings.BASE_DIR)/'admin_motivation/static/admin_motivation'
        css='\n'.join((static/name).read_text() for name in ('reports.css','reports_next.css','reports_performance.css','shareholders.css','shareholder_today.css'))
        html=re.sub(r'<(?:link|script)\b[^>]*(?:href|src)=[^>]*>(?:</script>)?','',response.content.decode())
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path=os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE') or None,headless=True)
            try:
                page=browser.new_page(viewport={'width':1440,'height':1100})
                page.set_content(html);feature=page.locator('.sh-page').evaluate('el=>el.outerHTML')
                page.set_content('<style>body{margin:20px;font:14px system-ui}*{box-sizing:border-box}'+css+'</style><div class="content-wrapper">'+feature+'</div>')
                expect(page.get_by_role('link',name='По партнёрам',exact=True)).to_have_attribute('aria-current','page')
                root=page.locator('.partner-premiums>details').first
                expect(root.locator(':scope>summary')).to_contain_text('Партнёр A')
                root.locator(':scope>summary').click()
                family=root.locator('.partner-premium-node').first
                expect(family.locator(':scope>summary')).to_contain_text('RAC')
                family.locator(':scope>summary').click()
                expect(family.locator('.partner-premium-leaf')).to_contain_text('Товар A')
                for width in (1440,390):
                    page.set_viewport_size({'width':width,'height':1100})
                    self.assertTrue(page.locator('.today-shell').evaluate('el=>el.scrollWidth<=el.clientWidth+1'))
                    page.locator('[data-partner-premiums]').screenshot(path=f'/workspace/partner-premium-{width}.png')
            finally:browser.close()
