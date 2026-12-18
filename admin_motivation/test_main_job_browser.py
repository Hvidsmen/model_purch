import os
from unittest import skipUnless
from urllib.parse import urlsplit
from django.test import TestCase
from django.urls import reverse
from . import test_main_calculation_job as fixtures


@skipUnless(os.environ.get('RUN_BROWSER_TESTS')=='1','Browser checks are opt-in')
class MainJobBrowserTests(TestCase):
    setUp=fixtures.MainJobTests.setUp

    def test_three_cards_settings_and_independent_status(self):
        from playwright.sync_api import sync_playwright,expect
        from django.contrib.staticfiles import finders
        from pathlib import Path
        path=reverse('motivation_main_calculations')
        monitor=reverse('motivation_main_job_monitor')
        html=self.client.get(path).content
        status=self.client.get(monitor).content
        static={}
        # Read all static assets before entering the browser's async callbacks.
        for name in ('admin_motivation/calculations.css','admin_motivation/main_job_monitor.js'):
            static['/static/'+name]=Path(finders.find(name)).read_bytes()
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox'])
            try:
                page=browser.new_page(viewport={'width':1440,'height':1000})
                def route(r):
                    url=urlsplit(r.request.url)
                    if url.path==path:r.fulfill(body=html,content_type='text/html')
                    elif url.path==monitor:r.fulfill(body=status,content_type='application/json')
                    elif url.path in static:r.fulfill(body=static[url.path],content_type='text/javascript' if url.path.endswith('.js') else 'text/css')
                    else:r.fulfill(body='',content_type='text/plain')
                page.route('**/*',route)
                page.goto('http://portal.test'+path)
                expect(page.get_by_role('heading',name='Основной расчёт · 2026',exact=True)).to_be_visible()
                expect(page.get_by_role('heading',name='Расчёт 2027 — план 100%',exact=True)).to_be_visible()
                expect(page.locator('#plan2027_plan')).to_be_visible()
                expect(page.get_by_role('button',name='Рассчитать и сохранить · 2027',exact=True)).to_be_visible()
                expect(page.locator('[data-main-job-stage]')).to_have_text('Готов к запуску')
                expect(page.get_by_role('heading',name='Д-Москва 2026',exact=True)).to_be_visible()
                page.get_by_text('Параметры и расписание основного задания',exact=True).click()
                expect(page.locator('#main_job_source_job')).to_be_visible()
                page.locator('#main_job_mode').first.select_option('daily')
                page.set_viewport_size({'width':390,'height':844})
                expect(page.get_by_role('button',name='Сохранить основное задание',exact=True)).to_be_visible()
                import json
                status = json.dumps(dict(state='running', stage='Партнёры · Директора', history=[],
                                         checked_at='10:44:00', elapsed_seconds=1560, progress_age_seconds=360))
                page.reload()
                expect(page.locator('[data-main-job-timing]')).to_contain_text('С последнего прогресса 6 мин')
                expect(page.locator('[data-main-job-warning]')).to_be_visible()
                expect(page.locator('[value="run_main_job"]')).to_be_disabled()
                status = json.dumps(dict(json.loads(status), recover_id='test-run', worker_alive=False))
                page.reload()
                expect(page.locator('[data-main-recover] button')).to_be_visible()
                expect(page.locator('[data-main-recover] input[name=run_id]')).to_have_value('test-run')
                status = json.dumps(dict(json.loads(status), worker_alive=True, worker_pid=123, sql_session_id=56))
                page.reload()
                expect(page.locator('[data-main-job-warning]')).to_contain_text('сеанса 56')
                expect(page.locator('[data-main-recover] button')).to_be_hidden()
            finally:browser.close()
