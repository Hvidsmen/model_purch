"""RUN_BROWSER_TESTS=1 enables the complete upload/preview/confirmation flow."""
import os
import importlib.util
from io import BytesIO
from concurrent.futures import ThreadPoolExecutor
from unittest import skipUnless
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.urls import reverse
from django.conf import settings
from openpyxl import Workbook
from base.testing import authorize_admin
from .models import Chanel,Subdivision,DirectorEmployee,PoliticianEmployee,SalesEmployee,BackOfficeEmployee


@skipUnless(os.environ.get('RUN_BROWSER_TESTS')=='1' and importlib.util.find_spec('playwright'),'Enable browser tests to run Chromium.')
class EmployeeNameImportBrowserTests(StaticLiveServerTestCase):
    def test_each_directory_upload_preserves_name_and_branch(self):
        user=authorize_admin(self.client)
        channel=Chanel.objects.create(chanel_name='Browser')
        Subdivision.objects.create(subdivision_key='A',subdivision_name='Филиал А',subdivision_global='A',chanel=channel)
        book=Workbook();book.active.append(['ФИО','Подразделение','Категория']);book.active.append(['Иванов Иван','A','Должна игнорироваться'])
        output=BytesIO();book.save(output);book.close()
        from playwright.sync_api import sync_playwright,expect
        with ThreadPoolExecutor(max_workers=1) as pool, sync_playwright() as p:
            browser=p.chromium.launch(executable_path=os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE') or None,headless=True)
            try:
                page=browser.new_page(viewport={'width':1200,'height':900})
                errors=[];page.on('pageerror',lambda error:errors.append(str(error)))
                page.context.add_cookies([{'name':settings.SESSION_COOKIE_NAME,'value':self.client.cookies[settings.SESSION_COOKIE_NAME].value,'url':self.live_server_url}])
                for kind,back in [('directors','motivation_director_directory'),('politicians','motivation_politicians'),('sales','motivation_sales_employees'),('backoffice','motivation_backoffice_employees')]:
                    page.goto(self.live_server_url+reverse('motivation_employee_import',args=[kind]))
                    page.locator('[name=file]').set_input_files({'name':'names.xlsx','mimeType':'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet','buffer':output.getvalue()})
                    page.get_by_role('button',name='Предварительный просмотр',exact=True).click()
                    expect(page.locator('tbody')).to_contain_text('Иванов Иван')
                    expect(page.locator('tbody')).to_contain_text('Филиал найден')
                    page.locator('[name=confirm]').check()
                    page.get_by_role('button',name='Загрузить сотрудников',exact=True).click()
                    expect(page.locator('section.content')).to_contain_text('Загрузка завершена')
                    page.goto(self.live_server_url+reverse(back))
                    expect(page.locator('tbody')).to_contain_text('Иванов Иван')
                    expect(page.locator('tbody')).to_contain_text('A')
                counts=pool.submit(lambda:(DirectorEmployee.objects.count(),PoliticianEmployee.objects.count(),SalesEmployee.objects.count(),BackOfficeEmployee.objects.count())).result()
                self.assertEqual(counts,(1,1,1,1));self.assertEqual(errors,[])
            finally:browser.close()
