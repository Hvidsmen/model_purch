import os
import re
from unittest import skipUnless
from django.test import TestCase
from django.urls import reverse
from . import test_distribution_shared as fixtures


@skipUnless(os.environ.get('RUN_BROWSER_TESTS')=='1','Browser checks are opt-in')
class DirectorKpiBrowserTests(TestCase):
    setUp=fixtures.SharedDistributionTests.setUp
    batch=fixtures.SharedDistributionTests.batch
    changes=fixtures.SharedDistributionTests.changes

    def test_kpi_form_bounds_names_and_separate_allocation_stage(self):
        from playwright.sync_api import sync_playwright
        batch=self.batch(confirm_kpi=False)
        response=self.client.get(reverse('motivation_distribution_detail',args=[batch.pk]))
        self.assertEqual(response.status_code,200)
        html=re.sub(r'<(?:link|script)\b[^>]*(?:href|src)=[^>]*>(?:</script>)?','',response.content.decode())
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox'])
            try:
                page=browser.new_page(viewport={'width':1440,'height':1000})
                page.set_content(html)
                button=page.get_by_role('button',name='Подтвердить KPI и перейти к распределению')
                field=page.locator('[name="kpi_kind_Политики"]')
                field.fill('0.5')
                personal=page.locator('[name="kpi_person_Политики"]')
                personal.fill('0')
                self.assertTrue(button.evaluate('el=>el.form.checkValidity()'))
                self.assertEqual(button.evaluate('el=>new FormData(el.form).get("kpi_person_Политики")'),'0')
                field.fill('1.01');self.assertFalse(button.evaluate('el=>el.form.checkValidity()'))
                field.fill('0.5')
                self.assertEqual(page.locator('[data-shared-input]').count(),0)
                page.set_viewport_size({'width':390,'height':844})
                button.scroll_into_view_if_needed()
                self.assertTrue(button.is_visible())
            finally:browser.close()
