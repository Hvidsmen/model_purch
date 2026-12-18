import smtplib
import ssl
from io import StringIO
from unittest.mock import ANY, patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.core.mail import send_mail
from django.test import SimpleTestCase, override_settings


@override_settings(EMAIL_HOST_PASSWORD='test-secret', EMAIL_HOST='smtp.example.org',
                   EMAIL_BACKEND='django.core.mail.backends.smtp.EmailBackend')
class PortalSmtpTests(SimpleTestCase):
    def setUp(self):
        mock = patch("smtplib.SMTP")
        self.smtp = mock.start()
        self.addCleanup(mock.stop)
        self.client_smtp = self.smtp.return_value

    def test_check_connects_without_mail(self):
        call_command('check_portal_smtp', stdout=StringIO())
        self.smtp.assert_called_once_with('smtp.example.org', 25, local_hostname=ANY, timeout=15)
        self.assertEqual([x[0] for x in self.client_smtp.method_calls], ['starttls', 'login', 'quit'])
        self.client_smtp.login.assert_called_once_with('motivation@daichi-info.ru', 'test-secret')

    @override_settings(EMAIL_HOST_PASSWORD='')
    def test_interactive_password_is_used_once(self):
        with patch('sys.stdin.isatty', return_value=True), patch(
                'base.management.commands.check_portal_smtp.getpass', return_value='temporary'):
            call_command('check_portal_smtp', prompt=True, stdout=StringIO())
        self.client_smtp.login.assert_called_once_with('motivation@daichi-info.ru', 'temporary')
        self.client_smtp.sendmail.assert_not_called()

    def test_mail_uses_sender(self):
        self.assertEqual(send_mail('Test', 'Body', None, ['test@example.org']), 1)
        self.assertEqual(self.client_smtp.sendmail.call_args.args[0], 'motivation@daichi-info.ru')

    def test_no_login_without_verified_tls(self):
        for error in (smtplib.SMTPNotSupportedError(), ssl.SSLCertVerificationError()):
            self.client_smtp.starttls.side_effect = error
            with self.assertRaises(CommandError):
                call_command('check_portal_smtp')
        self.client_smtp.login.assert_not_called()

    def test_missing_starttls_and_missing_auth_have_distinct_messages(self):
        self.client_smtp.starttls.side_effect = smtplib.SMTPNotSupportedError('private')
        with self.assertRaisesRegex(CommandError, 'не предлагает STARTTLS') as failure:
            call_command('check_portal_smtp')
        self.assertNotIn('private', str(failure.exception))
        self.client_smtp.login.assert_not_called()
        self.client_smtp.starttls.side_effect = None
        self.client_smtp.login.side_effect = smtplib.SMTPNotSupportedError('private')
        with self.assertRaisesRegex(CommandError, 'не предлагает SMTP AUTH') as failure:
            call_command('check_portal_smtp')
        self.assertNotIn('private', str(failure.exception))
        self.client_smtp.sendmail.assert_not_called()

    def test_auth_failure_does_not_echo_response(self):
        self.client_smtp.login.side_effect = smtplib.SMTPAuthenticationError(535, b'test-secret')
        with self.assertRaises(CommandError) as failure:
            call_command('check_portal_smtp')
        self.assertNotIn('test-secret', str(failure.exception))

    def test_no_password_or_trial_no_connection(self):
        for options in [dict(EMAIL_HOST_PASSWORD=''), dict(PORTAL_SQLSERVER_TRIAL=True)]:
            with self.settings(**options), self.assertRaises(CommandError):
                call_command('check_portal_smtp')
        self.smtp.assert_not_called()
