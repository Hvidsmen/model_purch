import os
from pathlib import Path
from unittest import skipUnless
from django.conf import settings
from django.test import TestCase
from django.urls import reverse
from . import test_curators as fixtures


@skipUnless(os.environ.get('RUN_BROWSER_TESTS') == '1', 'Browser checks are opt-in')
class AssignmentPickerTests(TestCase):
    setUp = fixtures.CuratorTests.setUp

    def test_add_remove_and_submit_preserves_other_assignments(self):
        from playwright.sync_api import sync_playwright, expect
        response = self.client.get(reverse('motivation_curators'), {'employee': self.employee.pk})
        self.assertEqual(response.status_code, 200)
        root = Path(settings.BASE_DIR) / 'admin_motivation/static/admin_motivation'
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE') or None, headless=True)
            try:
                page = browser.new_page()
                page.set_content(response.content.decode())
                page.add_script_tag(content=(root / 'curator_assignments.js').read_text())
                page.add_script_tag(content=(Path(settings.BASE_DIR) / 'base/static/base/searchable_filters.js').read_text())
                picker = page.locator('[data-curator-assignments]')
                expect(picker.locator('select[name=subdivisions]')).to_be_hidden()
                expect(picker.locator('li button')).to_have_count(2)
                picker.get_by_role('button', name='Убрать ' + str(self.a), exact=True).click()
                expect(picker.locator('li button')).to_have_count(1)
                trigger = picker.get_by_role('button', name='Подразделение для добавления', exact=True)
                expect(page.get_by_role('searchbox')).to_be_hidden()
                trigger.click()
                search = page.get_by_role('searchbox', name='Поиск: Подразделение для добавления')
                expect(search).to_be_focused()
                search.fill('неизвестный филиал')
                expect(page.get_by_text('Нет совпадений', exact=True)).to_be_visible()
                search.fill('мОсК')
                page.locator('.searchable-filter-options').get_by_role('button', name=str(self.a), exact=True).click()
                expect(search).to_be_hidden()
                picker.get_by_role('button', name='Добавить', exact=True).click()
                expect(picker.locator('li button')).to_have_count(2)
                picker.get_by_role('button', name='Убрать ' + str(self.b), exact=True).click()
                data = picker.evaluate('el => Array.from(new FormData(el.closest("form")).entries())')
                post = {}
                for key, value in data:
                    post.setdefault(key, []).append(value)
            finally:
                browser.close()
        result = self.client.post(reverse('motivation_curators') + f'?employee={self.employee.pk}', post)
        self.assertEqual(result.status_code, 302)
        self.assertEqual(list(self.employee.assigned_subdivisions().values_list('pk', flat=True)), [self.a.pk])
