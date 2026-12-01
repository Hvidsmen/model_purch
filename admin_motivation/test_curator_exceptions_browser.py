import os
from pathlib import Path
from unittest import skipUnless
from django.conf import settings
from django.test import TestCase
from django.urls import reverse
from . import test_curator_exceptions_2027 as fixtures


@skipUnless(os.environ.get('RUN_BROWSER_TESTS') == '1', 'Browser checks are opt-in')
class CuratorExceptionBrowserTests(TestCase):
    setUp_base = fixtures.CuratorExceptionTests.setUp_base
    setUp = fixtures.CuratorExceptionTests.setUp
    save = fixtures.CuratorExceptionTests.save
    excluded = fixtures.CuratorExceptionTests.excluded

    def test_toggle_survives_render_and_can_be_cleared_on_save(self):
        from playwright.sync_api import sync_playwright, expect
        branch=self.excluded()
        url=reverse('motivation_curators')+f'?employee={self.employee.pk}'
        response=self.client.get(url)
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path=os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE') or None,headless=True)
            try:
                page=browser.new_page()
                page.set_content(response.content.decode())
                root=Path(settings.BASE_DIR)
                page.add_script_tag(content=(root/'admin_motivation/static/admin_motivation/curator_assignments.js').read_text())
                row=page.locator('.cu-assignment-list li').filter(has_text='Катюша')
                toggle=row.get_by_role('checkbox')
                expect(toggle).to_be_checked()
                toggle.uncheck()
                # Another edit rebuilds the assignment list; the toggle must remain off.
                page.get_by_role('button',name='Убрать '+str(self.a),exact=True).click()
                expect(row.get_by_role('checkbox')).not_to_be_checked()
                pairs=page.locator('[data-curator-assignments]').evaluate('el => Array.from(new FormData(el.closest("form")).entries())')
                post={}
                for key,value in pairs:post.setdefault(key,[]).append(value)
            finally:browser.close()
        self.assertEqual(self.client.post(url,post).status_code,302)
        self.assertFalse(self.employee.included_excluded_2027(manager='all_objects').exists())
        self.assertTrue(self.employee.assigned_subdivisions().filter(pk=branch.pk).exists())
