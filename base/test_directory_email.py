import os
from types import SimpleNamespace
from unittest import skipUnless
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import TestCase
from django.urls import reverse

from .testing import authorize_test_case


class DirectoryEmailTests(TestCase):
    def setUp(self):
        authorize_test_case(self)
        self.url = reverse('portal_directory_email')
        self.data = {'username': r'daichi\testlogin'}
        domains = patch('base.directory_email.domain_map', return_value={'daichi':'daichi.local'})
        domains.start()
        self.addCleanup(domains.stop)

    @patch('base.directory_email.subprocess.run')
    def test_only_exact_account_and_valid_mail(self, worker):
        for name in ['testlogin', r'other\testlogin', r'daichi\*']:
            self.assertEqual(self.client.post(self.url, {'username': name}).status_code, 400)
        worker.assert_not_called()
        worker.return_value = SimpleNamespace(returncode=0, stdout=b'test@example.org')
        response = self.client.post(self.url, self.data)
        self.assertEqual(response.json(), {'email':'test@example.org'})
        self.assertIn('no-store', response['Cache-Control'])
        self.assertEqual(worker.call_args.kwargs['input'], b'daichi\ntestlogin\n')
        self.assertNotIn('testlogin', str(worker.call_args.args))
        for value in (b'', b'not-mail', b'a@example.org\nb@example.org'):
            worker.return_value.stdout = value
            self.assertEqual(self.client.post(self.url, self.data).status_code, 400)
        worker.return_value = SimpleNamespace(returncode=1, stdout=b'private')
        response = self.client.post(self.url, self.data)
        self.assertEqual(response.status_code, 503)
        self.assertNotIn(b'private', response.content)

    @patch('base.user_views.account_email')
    def test_admin_only(self, lookup):
        self.assertEqual(self.client.get(self.url).status_code, 405)
        self.client.force_login(User.objects.create_user('regular'))
        self.assertEqual(self.client.post(self.url, self.data).status_code, 403)
        lookup.assert_not_called()


@skipUnless(os.environ.get('RUN_BROWSER_TESTS') == '1', 'Optional Chromium check')
class EmailBrowserTests(StaticLiveServerTestCase):
    @patch('base.user_views.account_email', return_value='mail@example.org')
    @patch('base.user_views.search_accounts', return_value=[{'username': r'daichi\newstaff', 'full_name': 'Тест Иван'}])
    def test_existing_and_new(self, search, lookup):
        from playwright.sync_api import sync_playwright, expect
        authorize_test_case(self)
        target = User.objects.create(username=r'daichi\existing')
        url = self.live_server_url + reverse('portal_users')
        with sync_playwright() as driver:
            browser = driver.chromium.launch(executable_path=os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE'))
            page = browser.new_page()
            page.context.add_cookies([{'name': settings.SESSION_COOKIE_NAME,
                'value':self.client.cookies[settings.SESSION_COOKIE_NAME].value, 'url':self.live_server_url}])
            page.goto(url + f'?edit={target.pk}')
            page.locator('#ad-email').click()
            expect(page.locator('#id_email')).to_have_value('mail@example.org')
            expect(page.locator('#ad-email')).to_be_hidden()
            expect(page.locator('#access-pending-note')).to_be_visible()
            page.goto(url)
            page.get_by_text('Найти в Active Directory', exact=True).click()
            page.fill('#ad-query', 'Тест')
            page.locator('#ad-find').click()
            page.locator('.user-ad-result').click()
            expect(page.locator('#id_email')).to_have_value('mail@example.org')
            page.fill('#id_username', 'local')
            expect(page.locator('#id_email')).to_have_value('')
            expect(page.locator('#ad-email')).to_be_hidden()
            browser.close()
        target.refresh_from_db()
        self.assertFalse(target.email)
        self.assertEqual([c.args[0] for c in lookup.call_args_list], [target.username, r'daichi\newstaff'])
