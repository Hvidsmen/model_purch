import os
from urllib.parse import urlsplit,parse_qs
from unittest import skipUnless
from django.test import TestCase
from django.urls import reverse
from . import test_report_structure as fixtures


@skipUnless(os.environ.get('RUN_BROWSER_TESTS')=='1','Browser checks are opt-in')
class ReportStructureBrowserTests(TestCase):
    setUp=fixtures.MainStructureTests.setUp
    plan=fixtures.MainStructureTests.plan

    def test_year_navigation_main_snapshot_and_moscow_catalog(self):
        from playwright.sync_api import sync_playwright,expect
        plan=self.plan()
        pages={}
        for path,params in [(reverse('motivation_reports'),{}),(reverse('motivation_reports'),{'year':'2027'}),(reverse('motivation_main_plan_report',args=[plan.pk]),{}),(reverse('motivation_moscow_reports'),{})]:
            response=self.client.get(path,params)
            key=path+('?year=2027' if params else '')
            pages[key]=(response.status_code,response.content,response.get('Content-Type','text/html'))
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox'])
            try:
                page=browser.new_page(viewport={'width':1440,'height':1000})
                def route(request_route):
                    request=request_route.request;url=urlsplit(request.url)
                    if '/static/' in url.path:
                        from django.contrib.staticfiles.finders import find
                        from pathlib import Path
                        import mimetypes
                        path=find(url.path.split('/static/',1)[1])
                        if path:
                            request_route.fulfill(body=Path(path).read_bytes(),content_type=mimetypes.guess_type(path)[0] or 'application/octet-stream');return
                        request_route.fulfill(status=404,body='');return
                    key=url.path+('?' + url.query if url.query else '')
                    status,body,content_type=pages.get(key,(404,b'Not found','text/plain'))
                    request_route.fulfill(status=status,body=body,content_type=content_type)
                page.route('**/*',route)
                page.goto('http://portal.test'+reverse('motivation_reports'))
                expect(page.get_by_role('heading',name='Отчёты основного расчёта · 2026')).to_be_visible()
                catalog=page.locator('.main-report-catalog')
                expect(catalog.locator('.report-card-visual img')).to_have_count(6)
                page.wait_for_function("Array.from(document.querySelectorAll('.report-card-visual img')).every(i => i.complete && i.naturalWidth > 0)")
                expect(catalog.get_by_text('Последний сохранённый расчёт',exact=False)).to_have_count(0)
                expect(catalog.locator('a').filter(has_text='Д-Москва 2026')).to_have_count(0)
                page.screenshot(path='/tmp/main-report-cards.png',full_page=True)
                page.get_by_role('navigation',name='Мотивация').get_by_role('link',name='2027',exact=True).click()
                expect(page.get_by_role('heading',name='Отчёты основного расчёта · 2027')).to_be_visible()
                page.get_by_role('link',name='Плановая премия сотрудников · 100% плана').click()
                expect(page.get_by_role('cell',name='Иванов',exact=True)).to_be_visible()
                page.goto('http://portal.test'+reverse('motivation_moscow_reports'))
                expect(page.get_by_role('heading',name='Д-Москва 2026 · Отчёты')).to_be_visible()
                page.set_viewport_size({'width':390,'height':844})
                expect(page.get_by_role('heading',name='Д-Москва 2026 · Отчёты')).to_be_visible()
            finally:browser.close()
