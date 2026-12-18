import os
from unittest import skipUnless
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.mail import send_mail
from django.test import TestCase, Client, override_settings
from django.urls import reverse

from portal import smtp
from .testing import authorize_admin


@override_settings(EMAIL_BACKEND='portal.smtp.PortalBackend', EMAIL_HOST_PASSWORD='')
class SmtpUiTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.settings_dir = override_settings(BASE_DIR=folder.name)
        self.settings_dir.enable()
        self.addCleanup(self.settings_dir.disable)
        self.admin = authorize_admin(self.client)
        self.url = reverse('portal_smtp')
        self.data = {'action':'save', 'password':' example-test-987! '}

    @override_settings(EMAIL_HOST_PASSWORD='example-password', EMAIL_HOST='10.10.5.186', EMAIL_PORT=25)
    @patch('smtplib.SMTP')
    def test_plain_requires_confirmation_and_applies_to_check_and_send(self, server):
        client = server.return_value
        enable = {'action': 'plain', 'confirm_plain': 'yes'}
        self.assertEqual(self.client.post(self.url, enable).status_code, 403)
        self.client.post(self.url, {'action':'plain'}, secure=True)
        self.assertFalse(smtp.plain_enabled())
        self.client.post(self.url, enable, secure=True)
        self.assertTrue(smtp.plain_enabled())
        server.assert_not_called()
        self.client.post(self.url, {'action':'check'}, secure=True)
        page = self.client.get(self.url, secure=True)
        self.assertContains(page, 'Без TLS · Вход SMTP проверен')
        self.assertContains(page, 'Вернуть STARTTLS')
        client.sendmail.assert_not_called()
        send_mail('test', 'body', None, ['test@example.org'])
        client.starttls.assert_not_called()
        self.assertEqual(client.login.call_count, 2)
        client.sendmail.assert_called_once()
        for change in (dict(EMAIL_HOST='other.example.org'), dict(EMAIL_PORT=587),
                       dict(EMAIL_HOST_USER='other@example.org')):
            with self.settings(**change):
                self.assertFalse(smtp.plain_enabled())
                with self.assertRaises(smtp.MailError):
                    smtp.set_plain(True, confirmed=True)
        self.client.post(self.url, {'action':'starttls'}, secure=True)
        self.assertFalse(smtp.plain_enabled())
        send_mail('test', 'body', None, ['test@example.org'])
        client.starttls.assert_called_once()

    def test_only_admin_https_csrf(self):
        self.assertNotContains(self.client.get(self.url), 'type="password"')
        self.assertEqual(self.client.post(self.url, self.data).status_code, 403)
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.admin)
        self.assertEqual(strict.post(self.url, self.data, secure=True).status_code, 403)
        with self.settings(PORTAL_SQLSERVER_TRIAL=True):
            self.assertEqual(self.client.get(self.url, secure=True).status_code, 403)
        self.client.force_login(User.objects.create_user('regular-user'))
        self.assertEqual(self.client.get(self.url, secure=True).status_code, 403)
        self.assertEqual(self.client.post(self.url, self.data, secure=True).status_code, 403)
        self.assertFalse(smtp.secret_file().exists())

    @patch('portal.smtp._crypt')
    @patch('smtplib.SMTP')
    def test_save_check_replace_and_send(self, server, api):
        crypto = api.return_value
        crypto.CryptProtectData.return_value = b'cipher'
        crypto.CryptUnprotectData.return_value = ('description', self.data['password'].encode())
        self.assertContains(self.client.get(self.url, secure=True), 'type="password"')
        response = self.client.post(self.url, self.data, secure=True)
        self.assertEqual(response.status_code, 302)
        server.assert_not_called()
        self.assertEqual(smtp.secret_file().read_bytes(), b'cipher')
        crypto.CryptProtectData.assert_called_once_with(self.data['password'].encode(), 'PortalComp SMTP', None, None, None, 1)
        page = self.client.get(self.url, secure=True)
        self.assertContains(page, 'Проверить подключение')
        self.assertNotContains(page, self.data['password'].strip())
        self.assertIn('no-store', page['Cache-Control'])
        self.client.post(self.url, {'action':'check'}, secure=True)
        self.assertContains(self.client.get(self.url, secure=True), 'Письмо не отправлялось')
        server.return_value.login.assert_called_once_with('motivation@daichi-info.ru', self.data['password'])
        server.return_value.sendmail.assert_not_called()
        crypto.CryptProtectData.return_value = b'cipher2'
        self.client.post(self.url, dict(self.data, password='updated'), secure=True)
        crypto.CryptUnprotectData.return_value = ('description', b'updated')
        send_mail('test', 'body', None, ['test@example.org'])
        server.return_value.login.assert_called_with('motivation@daichi-info.ru', 'updated')

    @patch('portal.smtp._crypt')
    def test_failed_or_empty_save_preserves_previous(self, api):
        api.return_value.CryptProtectData.return_value = b'old'
        smtp.store('previous')
        api.return_value.CryptProtectData.side_effect = OSError('private-value')
        for value in ('', 'private-value'):
            self.client.post(self.url, dict(self.data, password=value), secure=True)
            self.assertNotContains(self.client.get(self.url, secure=True), 'private-value')
            self.assertEqual(smtp.secret_file().read_bytes(), b'old')

    @skipUnless(os.name == 'nt', 'Windows DPAPI only')
    def test_native_roundtrip(self):
        smtp.store(self.data['password'])
        self.assertEqual(smtp.password(), self.data['password'])

    @skipUnless(os.environ.get('RUN_BROWSER_TESTS') == '1', 'Optional Chromium check')
    def test_password_form_in_browser(self):
        from playwright.sync_api import sync_playwright
        from django.contrib.staticfiles import finders
        from pathlib import Path
        html = self.client.get(self.url, secure=True).content.decode()
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE'))
            page = browser.new_page()
            page.set_content(html)
            for css in ['vendor/bootstrap-5.3.2/bootstrap.min.css','base/portal.css','base/admin_ux.css']:
                path = finders.find(css)
                if path:
                    page.add_style_tag(content=Path(path).read_text())
            for width in (1280, 375):
                page.set_viewport_size(dict(width=width, height=800))
                field = page.get_by_label('Пароль SMTP', exact=True)
                self.assertTrue(field.is_visible())
                self.assertEqual(field.get_attribute('type'), 'password')
                self.assertTrue(page.get_by_role('button', name='Сохранить пароль').is_visible())
                self.assertTrue(page.locator('.smtp-panel').evaluate('(p)=>p.scrollWidth <= p.clientWidth + 1'))
            browser.close()
