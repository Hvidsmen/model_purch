import os
from pathlib import Path
from unittest import skipUnless
from unittest.mock import patch
from types import SimpleNamespace
from django.test import SimpleTestCase
from django.template.loader import render_to_string
from . import test_sidebar_menu as fixtures


@skipUnless(os.environ.get('RUN_BROWSER_TESTS')=='1','Browser checks are opt-in')
class MoscowMenuBrowserTests(SimpleTestCase):
    def test_report_submenu_does_not_close_moscow_parent(self):
        from playwright.sync_api import sync_playwright,expect
        ctx=fixtures.context('motivation_report_next')
        ctx['request'].user=SimpleNamespace(is_authenticated=True)
        ctx['request'].resolver_match.kwargs={'kind':'team'}
        with patch('admin_motivation.services.reports_next.available',return_value={'team':('Премии команды',''),'detail':('Детальный расчёт','')}),patch('admin_motivation.templatetags.motivation_navigation.navigation_subdivisions',return_value=[]):
            html=render_to_string('admin_motivation/_sidebar_menu.html',ctx)
        js=Path(__file__).parent.joinpath('static/admin_motivation/sidebar_menu.js').read_text()
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox'])
            try:
                page=browser.new_page(viewport={'width':390,'height':844})
                page.set_content('<div id="portal-sidebar">'+html+'</div>')
                page.add_script_tag(content=js)
                parent=page.locator('details.motivation-menu-group').filter(has=page.get_by_role('link',name='2026',exact=True))
                child=page.locator('.motivation-menu-subgroup')
                expect(page.get_by_role('link',name='2026',exact=True)).to_be_visible()
                expect(page.get_by_role('link',name='2027',exact=True)).to_be_visible()
                expect(page.get_by_role('link',name='Премии команды',exact=True)).to_be_visible()
                child.locator('summary').click()
                expect(parent).to_have_attribute('open','')
                child.locator('summary').click()
                expect(parent).to_have_attribute('open','')
                expect(page.get_by_role('link',name='Детальный расчёт',exact=True)).to_be_visible()
                expect(page.get_by_role('link',name='Премии команды',exact=True)).to_have_attribute('aria-current','page')
            finally:browser.close()
