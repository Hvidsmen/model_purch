import os
from unittest import skipUnless
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.core import mail
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse


@override_settings(PORTAL_PUBLIC_URL='https://portal.example.com', EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class InvitationTests(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_superuser('admin'))
        self.url = reverse('portal_users')
        self.account = User.objects.create(username=r'domain\user', email='employee@example.com')
        self.data = dict(action='invite', user=self.account.pk, recipient=self.account.email)
        cache.clear()
        self.addCleanup(cache.clear)

    def test_list_invite_keeps_filters_and_checks_recipient(self):
        url = self.url + '?q=user&role=none'
        data = dict(self.data, source='list')
        response = self.client.post(url, dict(data, recipient='other@example.org'), HTTP_ACCEPT='application/json')
        self.assertEqual(response.json()['level'], 'error')
        self.assertFalse(mail.outbox)
        self.assertRedirects(self.client.post(url, data), url)
        self.assertEqual(mail.outbox[0].to, [self.account.email])
        self.assertEqual(self.client.post(url, data, HTTP_ACCEPT='application/json').json()['level'], 'warning')
        self.assertEqual(len(mail.outbox), 1)

    def test_one_invitation_to_saved_email_only(self):
        self.assertContains(self.client.get(self.url, {'edit': self.account.pk}), 'Отправить приглашение')
        self.client.post(self.url, dict(self.data, recipient='other@example.com'))
        self.assertFalse(mail.outbox)
        self.client.post(self.url, self.data)
        self.client.post(self.url, self.data)
        message, = mail.outbox
        self.assertEqual(message.to, [self.account.email])
        self.assertIn('https://portal.example.com/accounts/login/', message.body)
        self.assertIn(self.account.username, message.body)
        self.assertIn('Windows', message.body)
        self.account.refresh_from_db()
        self.assertTrue(self.account.is_active)

    def test_invitation_without_projects_escapes_name(self):
        self.account.first_name = 'Анна <test>'
        self.account.save()
        self.client.post(self.url, self.data)
        message, = mail.outbox
        html, kind = message.alternatives[0]
        self.assertEqual(kind, 'text/html')
        self.assertIn('Анна &lt;test&gt;', html)
        self.assertIn('Пока нет доступных проектов', html)
        self.assertNotIn('Портал SB', html)

    @skipUnless('sales_planning' in settings.PLANNING_SB_APPS, 'Requires sales planning in SB')
    def test_sales_invite_respects_branch_scope_and_project_deny(self):
        from django.contrib.auth.models import Group
        from .models import UserProjectAccess
        from .access import ANALYST
        from .invitations import invitation_projects
        grant = UserProjectAccess.objects.create(user=self.account, project='split_monitoring', role=ANALYST)
        self.account.groups.add(Group.objects.create(name='sales_branch:Филиал А'))
        project, = invitation_projects(self.account, '/login/')
        section, = project['sections']
        self.assertEqual(section['title'], 'Планирование продаж')
        self.assertEqual(section['role'], 'Доступ по специальным группам')
        self.assertEqual(section['url'], '/login/?next=%2Fplanning%2Fsales%2F')
        grant.role = ''
        grant.save()
        self.assertEqual(list(invitation_projects(self.account, '/login/')), [])

    @skipUnless(settings.PLANNING_SB_APPS, 'Requires Planning')
    @override_settings(PLANNING_DATA_SOURCE='dwh', PLANNING_STOCK_URL='')
    def test_project_tree_uses_recipient_grants(self):
        from django.contrib.auth.models import Group
        from .models import UserProjectAccess, GroupProjectAccess
        from .access import ANALYST, PLANNER
        from urllib.parse import urlencode
        group = Group.objects.get_or_create(name='vrf_editors')[0]
        self.account.groups.add(group, Group.objects.get_or_create(name='sb_rac_viewers')[0])
        for project in ('split_monitoring', 'dashboards'):
            GroupProjectAccess.objects.create(group=group, project=project, role=ANALYST)
        UserProjectAccess.objects.create(user=self.account, project='dashboards', role='')
        UserProjectAccess.objects.create(user=self.account, project='sales_planning', role=PLANNER,
                                         sales_plan_groups=['Тестовая группа'])
        self.client.post(self.url, self.data)
        message, = mail.outbox
        html, kind = message.alternatives[0]
        for text in (html, message.body):
            for label in ('Портал SB', 'Аналитик', 'VRF', 'Изменение', 'RAC', 'Чтение', 'Тестовая группа'):
                self.assertIn(label, text)
            for label in ('Дашборды', 'Мотивация', 'PROF', 'vrf_editors', 'Администратор'):
                self.assertNotIn(label, text)
        for route in ('split_monitoring_index', 'vrf_plan:index', 'rac_plan:index', 'sales_planning_index'):
            url = 'https://portal.example.com/accounts/login/?' + urlencode({'next': reverse(route)})
            self.assertIn(f'href="{url}"', html)
            self.assertIn(url, message.body)

    def test_opt_in_create_only(self):
        data = dict(username='local', email='local@example.com', is_active='on',
                    password1='Test-local-1721!', password2='Test-local-1721!')
        self.assertEqual(self.client.post(self.url, data).status_code, 302)
        self.assertFalse(mail.outbox)
        self.client.post(self.url, dict(data, username='newlocal', email='', invite_new='yes'))
        self.assertFalse(User.objects.filter(username='newlocal').exists())
        self.assertEqual(self.client.post(self.url, dict(data, username='newlocal', invite_new='yes')).status_code, 302)
        message, = mail.outbox
        self.assertIn('newlocal', message.body)
        self.assertNotIn(data['password1'], message.body)
        self.assertNotIn('Windows', message.body)

    def test_disabled_preview_and_non_admin_denied(self):
        self.account.is_active = False
        self.account.save()
        self.client.post(self.url, self.data)
        self.account.is_active = True
        self.account.save()
        self.client.post(reverse('portal_user_preview'), {'user': self.account.pk})
        self.assertEqual(self.client.post(self.url, self.data).status_code, 403)
        self.client.force_login(self.account)
        self.assertEqual(self.client.post(self.url, self.data).status_code, 403)
        self.assertFalse(mail.outbox)

    def test_smtp_failure_allows_retry(self):
        with patch('base.invitations.send_mail', side_effect=OSError('sensitive')):
            response = self.client.post(self.url, self.data, follow=True)
            self.assertContains(response, 'Приглашение не отправлено')
            self.assertNotContains(response, 'sensitive')
        self.client.post(self.url, self.data)
        self.assertEqual(len(mail.outbox), 1)

    @override_settings(PORTAL_SQLSERVER_TRIAL=True)
    def test_trial(self):
        self.client.post(self.url, self.data)
        self.assertFalse(mail.outbox)


@skipUnless(os.environ.get('RUN_BROWSER_TESTS') == '1', 'Optional Chromium check')
@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class InviteBrowserTests(StaticLiveServerTestCase):
    def test_send_from_filtered_list(self):
        from playwright.sync_api import sync_playwright, expect
        self.client.force_login(User.objects.create_superuser('admin'))
        target = User.objects.create(username='invite-test', email='test@example.org')
        cache.clear()
        self.addCleanup(cache.clear)
        with sync_playwright() as driver:
            browser = driver.chromium.launch(executable_path=os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE'))
            page = browser.new_page()
            page.context.add_cookies([{'name': settings.SESSION_COOKIE_NAME, 'value': self.client.cookies[settings.SESSION_COOKIE_NAME].value, 'url': self.live_server_url}])
            url = self.live_server_url + reverse('portal_users') + '?q=invite-test'
            page.goto(url)
            page.fill('#id_first_name', 'Черновик')
            card = page.locator('.user-card')
            expect(card).to_contain_text(target.email)
            card.get_by_role('button', name='Отправить приглашение').click()
            expect(card.locator('[role=status]')).to_contain_text('Приглашение отправлено')
            expect(page).to_have_url(url)
            expect(page.locator('#id_first_name')).to_have_value('Черновик')
            page.set_viewport_size({'width':390,'height':844})
            self.assertTrue(card.evaluate('el => el.scrollWidth <= el.clientWidth + 1'))
            self.assertEqual(mail.outbox[0].to, [target.email])
            browser.close()

    def test_send_from_editor(self):
        from playwright.sync_api import sync_playwright, expect
        self.client.force_login(User.objects.create_superuser('admin'))
        target = User.objects.create(username='invite-test', email='test@example.org')
        cache.clear()
        self.addCleanup(cache.clear)
        with sync_playwright() as driver:
            browser = driver.chromium.launch(executable_path=os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE'))
            page = browser.new_page()
            page.context.add_cookies([{'name': settings.SESSION_COOKIE_NAME, 'value': self.client.cookies[settings.SESSION_COOKIE_NAME].value, 'url': self.live_server_url}])
            page.goto(self.live_server_url + reverse('portal_users') + f'?edit={target.pk}')
            button = page.locator('#portal-invite button')
            page.fill('#id_email', 'changed@example.org')
            expect(button).to_be_disabled()
            page.fill('#id_email', target.email)
            expect(button).to_be_enabled()
            button.click()
            expect(page.get_by_text('Приглашение отправлено на test@example.org.')).to_be_in_viewport()
            self.assertEqual(len(mail.outbox), 1)
            browser.close()
