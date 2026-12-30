import importlib.util
import os
from unittest import skipUnless
from django.contrib.auth.models import User
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.conf import settings
from django.urls import reverse
from base.testing import authorize_test_case
from .access import FINANCIER, ANALYST, ADMIN, ensure_roles


@skipUnless(os.environ.get('RUN_BROWSER_TESTS') == '1' and importlib.util.find_spec('playwright'), 'Optional Chromium check')
class ProjectPermissionsBrowserTests(StaticLiveServerTestCase):
    def test_admin_assigns_independent_projects_and_previews_combined_access(self):
        from playwright.sync_api import sync_playwright, expect
        authorize_test_case(self); ensure_roles()
        with sync_playwright() as driver:
            browser=driver.chromium.launch(executable_path=os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE'),headless=True)
            page=browser.new_page(viewport={'width':1440,'height':1050})
            page.context.add_cookies([{'name':settings.SESSION_COOKIE_NAME,'value':self.client.cookies[settings.SESSION_COOKIE_NAME].value,'url':self.live_server_url}])
            errors=[];page.on('pageerror',lambda error:errors.append(str(error)))
            page.goto(self.live_server_url+reverse('portal_users'))
            page.locator('#id_username').fill('DOMAIN\\projects-browser')
            page.locator('#id_motivation_role').select_option(FINANCIER)
            page.locator('#id_purchases_role').select_option('')
            page.locator('#id_dashboards_role').select_option(ANALYST)
            page.get_by_role('button',name='Добавить пользователя',exact=True).click()
            card=page.locator('.user-card').filter(has_text='domain\\projects-browser')
            expect(card).to_contain_text('Мотивация: Финансист')
            expect(card).to_contain_text('Дашборды: Аналитик')
            card.get_by_role('button',name='Посмотреть как пользователь',exact=True).click()
            expect(page.locator('.portal-project-card')).to_have_count(2)
            response=page.goto(self.live_server_url+reverse('dashboards_index'))
            self.assertEqual(response.status,200)
            expect(page.locator('.portal-user')).to_contain_text('Аналитик')
            response=page.goto(self.live_server_url+reverse('global_coeff_admin_motivation'))
            self.assertEqual(response.status,403)
            response=page.goto(self.live_server_url+reverse('motivation_discount_segments'))
            self.assertEqual(response.status,200)
            expect(page.locator('.viewer-notice')).to_contain_text('Финансист')
            page.get_by_role('button',name='Вернуться к администратору',exact=True).click()
            page.goto(self.live_server_url+reverse('portal_user_groups'))
            page.locator('#id_name').fill('Dashboards administrators')
            page.locator('#id_motivation_role').select_option('')
            page.locator('#id_purchases_role').select_option('')
            page.locator('#id_dashboards_role').select_option(ADMIN)
            expect(page.get_by_role('combobox',name='Портал SB',exact=True)).to_be_visible()
            page.locator('#id_split_monitoring_role').select_option(ANALYST)
            page.get_by_role('button',name='Создать группу',exact=True).click()
            expect(page.locator('[data-group-card]').filter(has_text='Dashboards administrators')).to_contain_text('Дашборды: Администратор')
            expect(page.locator('[data-group-card]').filter(has_text='Dashboards administrators')).to_contain_text('Портал SB: Аналитик')
            page.locator('[data-group-card]').filter(has_text='Dashboards administrators').get_by_role('link',name='Настроить').click()
            expect(page.locator('#id_split_monitoring_role')).to_have_value(ANALYST)
            page.screenshot(path='/tmp/project-permissions-groups.png',full_page=True)
            self.assertEqual(errors,[])
            browser.close()

    def test_project_buttons_filter_users_groups_and_keep_navigation(self):
        from playwright.sync_api import sync_playwright, expect
        from .models import GroupProjectAccess
        from django.contrib.auth.models import Group
        authorize_test_case(self)
        analyst=User.objects.create_user('browser-dashboard-analyst')
        buyer=User.objects.create_user('browser-purchasing-user')
        dashboards=Group.objects.create(name='Browser dashboard analysts')
        purchases=Group.objects.create(name='Browser purchasing staff')
        GroupProjectAccess.objects.create(group=dashboards,project='dashboards',role=ANALYST)
        GroupProjectAccess.objects.create(group=purchases,project='purchases',role=ADMIN)
        dashboards.user_set.add(analyst);purchases.user_set.add(buyer)
        with sync_playwright() as driver:
            browser=driver.chromium.launch(executable_path=os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE'),headless=True)
            page=browser.new_page(viewport={'width':1440,'height':1050})
            page.context.add_cookies([{'name':settings.SESSION_COOKIE_NAME,'value':self.client.cookies[settings.SESSION_COOKIE_NAME].value,'url':self.live_server_url}])
            errors=[];page.on('pageerror',lambda error:errors.append(str(error)))
            page.goto(self.live_server_url+reverse('portal_users'))
            tabs=page.locator('.access-project-tabs')
            tabs.get_by_role('link',name='Дашборды',exact=True).click()
            expect(page.locator('.user-catalog-sections')).to_contain_text(analyst.username)
            expect(page.locator('.user-catalog-sections')).not_to_contain_text(buyer.username)
            page.locator('#portal-main').get_by_role('link',name='Группы пользователей',exact=True).click()
            expect(page).to_have_url(self.live_server_url+reverse('portal_user_groups')+'?project=dashboards')
            expect(page.locator('[data-group-card]')).to_have_count(1)
            expect(page.locator('[data-group-card]')).to_contain_text(dashboards.name)
            page.get_by_role('link',name='Настроить →',exact=True).click()
            expect(page.locator('.access-project-tabs [aria-current="page"]')).to_have_text('Дашборды')
            page.get_by_role('link',name='Пользователи и роли',exact=True).click()
            page.locator('.access-project-tabs').get_by_role('link',name='Модель закупок',exact=True).click()
            expect(page.locator('.user-catalog-sections')).to_contain_text(buyer.username)
            expect(page.locator('.user-catalog-sections')).not_to_contain_text(analyst.username)
            page.screenshot(path='/tmp/project-filter-users.png',full_page=True)
            page.set_viewport_size({'width':390,'height':844})
            self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'),390)
            self.assertEqual(errors,[])
            browser.close()

    def test_motivation_tree_navigation(self):
        from playwright.sync_api import sync_playwright, expect
        from admin_motivation import models as m
        authorize_test_case(self)
        branch = m.Subdivision.objects.create(subdivision_key='Д-Тест', subdivision_name='Д-Тест',
            chanel=m.Chanel.objects.create(chanel_name='Канал тест'))
        m.SalesEmployee.objects.create(full_name='Петров Иван', subdivision=branch)
        with sync_playwright() as driver:
            browser = driver.chromium.launch(executable_path=os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE'))
            page = browser.new_page(viewport={'width':1440, 'height':950})
            page.context.add_cookies([{'name':settings.SESSION_COOKIE_NAME,
                'value':self.client.cookies[settings.SESSION_COOKIE_NAME].value, 'url':self.live_server_url}])
            page.goto(self.live_server_url+reverse('portal_users')+'?project=motivation')
            page.get_by_text('Д-Тест', exact=True).first.click()
            page.locator('.org-role summary').filter(has_text='Продажи').click()
            page.get_by_text('Предоставить доступ', exact=True).click()
            expect(page.locator('#id_motivation_role')).to_have_value('Продажи')
            expect(page.locator('#id_report_subdivision')).to_have_value(str(branch.pk))
            expect(page.locator('#id_report_author')).to_have_value('Петров Иван')
            page.locator('input[name=q]').fill('петров')
            page.locator('input[name=q]').press('Enter')
            expect(page.locator('.org-person')).to_be_visible()
            page.screenshot(path='/tmp/motivation-tree.png')
            page.get_by_text('По ролям', exact=True).click()
            expect(page.locator('.org-person')).to_contain_text('Д-Тест')
            page.set_viewport_size({'width':390,'height':844})
            self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'),390)
            browser.close()

    @skipUnless(settings.PLANNING_SB_APPS, 'Requires Planning')
    def test_sb_admin_manages_only_section_grants(self):
        from playwright.sync_api import sync_playwright, expect
        from .models import UserProjectAccess
        manager = User.objects.create_user('sb-manager', first_name='Администратор', last_name='SB')
        UserProjectAccess.objects.create(user=manager, project='split_monitoring', role=ADMIN)
        self.client.force_login(manager)
        employee = User.objects.create_user('test-user', first_name='Алёна', last_name='Соколова')
        with sync_playwright() as driver:
            browser = driver.chromium.launch(executable_path=os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE'))
            page = browser.new_page(viewport={'width': 1460, 'height': 1050})
            page.context.add_cookies([{'name': settings.SESSION_COOKIE_NAME,
                                      'value': self.client.cookies[settings.SESSION_COOKIE_NAME].value,
                                      'url': self.live_server_url}])
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.goto(self.live_server_url + reverse('split_monitoring_index'))
            page.locator('.portal-welcome').screenshot(path='/tmp/sb-delegated-home.png')
            page.get_by_role('link', name='Права доступа', exact=True).click()
            expect(page.locator('#user-editor')).to_have_count(0)
            section = page.locator('#sb-vrf')
            section.locator('summary').first.click()
            search = section.get_by_placeholder('Поиск по ФИО или логину')
            search.fill('Соколова алена')
            section.get_by_role('option', name='Соколова Алёна · test-user').click()
            section.locator('[name=sb_level]').select_option('editors')
            section.get_by_role('button', name='Назначить').click()
            expect(section.locator('.sb-employee')).to_have_text('Алёна Соколова · test-user')
            expect(page.locator('.access-notice')).to_contain_text('VRF · test-user · Изменение')
            page.locator('.sb-permissions').screenshot(path='/tmp/sb-delegated-tree.png')
            page.set_viewport_size({'width': 390, 'height': 844})
            self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'), 390)
            section.screenshot(path='/tmp/sb-delegated-mobile.png')
            section.get_by_role('button', name='Снять доступ').click()
            expect(page.locator('.access-notice')).to_contain_text('Доступ снят')
            self.assertEqual(errors, [])
            browser.close()
        self.assertFalse(employee.groups.exists())

    @skipUnless(settings.PLANNING_SB_APPS, 'Requires Planning')
    def test_sb_admin_preview_grants_and_revokes_section_access(self):
        from playwright.sync_api import sync_playwright, expect
        from .models import UserProjectAccess
        authorize_test_case(self)
        manager = User.objects.create_user('i.lebedev', first_name='Иван', last_name='Лебедев')
        UserProjectAccess.objects.create(user=manager, project='split_monitoring', role=ADMIN)
        employee = User.objects.create_user('a.orlova', first_name='Анна', last_name='Орлова')
        preview = self.client.post(reverse('portal_user_preview'),
                                   {'user': manager.pk, 'preview_project': 'split_monitoring'})
        self.assertRedirects(preview, reverse('split_monitoring_index'), fetch_redirect_response=False)
        with sync_playwright() as driver:
            browser = driver.chromium.launch(executable_path=os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE'))
            page = browser.new_page(viewport={'width': 1460, 'height': 1050})
            page.context.add_cookies([{'name': settings.SESSION_COOKIE_NAME,
                                       'value': self.client.cookies[settings.SESSION_COOKIE_NAME].value,
                                       'url': self.live_server_url}])
            page.goto(self.live_server_url + preview.url)
            banner = page.get_by_text('Просмотр как Иван Лебедев')
            expect(banner).to_contain_text('Вы можете менять права в SB от своего имени.')
            expect(page.get_by_role('button', name='Обновить Портал SB', exact=True)).to_be_disabled()
            page.screenshot(path='/tmp/sb-preview-active.png')
            page.get_by_role('link', name='Права доступа', exact=True).click()
            expect(page).to_have_url(self.live_server_url + reverse('portal_users') + '?project=split_monitoring')
            expect(page.locator('#user-editor')).to_have_count(0)
            section = page.locator('#sb-vrf')
            section.locator('summary').first.click()
            section.get_by_placeholder('Поиск по ФИО или логину').fill('Орлова')
            section.get_by_role('option', name='Орлова Анна · a.orlova').click()
            section.locator('[name=sb_level]').select_option('editors')
            section.get_by_role('button', name='Назначить').click()
            expect(section.locator('.sb-employee')).to_have_text('Анна Орлова · a.orlova')
            expect(page.locator('.access-notice')).to_contain_text('VRF · a.orlova · Изменение')
            expect(banner).to_be_visible()
            page.screenshot(path='/tmp/sb-preview-granted.png', full_page=True)
            page.set_viewport_size({'width': 390, 'height': 844})
            self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'), 390)
            section.get_by_role('button', name='Снять доступ').click()
            expect(page.locator('.access-notice')).to_contain_text('Доступ снят')
            expect(section.locator('.sb-employee')).to_have_count(0)
            expect(banner).to_be_visible()
            browser.close()
        self.assertFalse(employee.groups.exists())

    @skipUnless(settings.PLANNING_SB_APPS, 'Requires Planning')
    def test_sb_employee_preview_buttons(self):
        from django.contrib.auth.models import Group
        from playwright.sync_api import sync_playwright, expect
        from .models import UserProjectAccess
        authorize_test_case(self)
        employee = User.objects.create(username='vrf-employee')
        employee.groups.add(Group.objects.get(name='vrf_editors'))
        UserProjectAccess.objects.create(user=employee, project='split_monitoring', role=ANALYST)
        target = User.objects.create(username='search-login', first_name='Алёна', last_name='Скоробагатько')
        with sync_playwright() as driver:
            browser = driver.chromium.launch(executable_path=os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE'))
            page = browser.new_page()
            page.context.add_cookies([{'name': settings.SESSION_COOKIE_NAME,
                                       'value': self.client.cookies[settings.SESSION_COOKIE_NAME].value,
                                       'url': self.live_server_url}])
            for selector in ('#sb-vrf', '#user-editor'):
                page.goto(self.live_server_url + reverse('portal_users') +
                          f'?project=split_monitoring&section=vrf&edit={employee.pk}')
                page.locator(selector).get_by_text('Посмотреть как сотрудник', exact=True).click()
                expect(page).to_have_url(self.live_server_url + reverse('split_monitoring_index'))
                expect(page.get_by_text('Просмотр как vrf-employee', exact=False)).to_be_visible()
                page.get_by_text('Вернуться к администратору', exact=True).click()
            page.goto(self.live_server_url + reverse('portal_users') + '?project=split_monitoring&section=vrf')
            section = page.locator('#sb-vrf')
            search = section.get_by_placeholder('Поиск по ФИО или логину')
            search.fill('СКОРО алена')
            section.get_by_role('option', name='Скоробагатько Алёна · search-login').click()
            account = section.locator('select[name=sb_account]')
            expect(account).to_have_value(str(target.pk))
            search.fill('missing-account')
            expect(account).to_have_value('')
            expect(section.get_by_text('Нет совпадений')).to_be_visible()
            search.fill('SEARCH-LOGIN')
            search.press('ArrowDown')
            search.press('Enter')
            expect(account).to_have_value(str(target.pk))
            section.get_by_role('button', name='Назначить').click()
            expect(section.get_by_role('link', name='Алёна Скоробагатько · search-login')).to_be_visible()
            browser.close()

    def test_search_and_edit_without_leave_dialog(self):
        from playwright.sync_api import sync_playwright, expect
        authorize_test_case(self)
        target = User.objects.create(username='search-user')
        dialogs = []

        def accept(dialog):
            dialogs.append(dialog.type)
            dialog.accept()

        with sync_playwright() as driver:
            browser = driver.chromium.launch(executable_path=os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE'))
            page = browser.new_page()
            page.context.add_cookies([{'name': settings.SESSION_COOKIE_NAME,
                                       'value': self.client.cookies[settings.SESSION_COOKIE_NAME].value,
                                       'url': self.live_server_url}])
            page.on('dialog', accept)
            page.goto(self.live_server_url + reverse('portal_users'))
            page.fill('#id_username', 'draft-user')
            page.fill('input[name=q]', target.username)
            with page.expect_navigation():
                page.press('input[name=q]', 'Enter')
            page.fill('#id_first_name', 'Черновик')
            page.locator('.user-card').get_by_text('Настроить →').click()
            expect(page.locator('#user-editor h2')).to_have_text(target.username)
            expect(page.locator('#id_first_name')).to_have_value('')
            self.assertEqual(dialogs, [])
            browser.close()
        self.assertFalse(User.objects.filter(username='draft-user').exists())
