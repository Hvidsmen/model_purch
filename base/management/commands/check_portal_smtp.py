import smtplib
import ssl
import sys
from getpass import getpass

from django.conf import settings
from django.core.mail.backends.smtp import EmailBackend
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = 'Проверить STARTTLS и вход на SMTP без отправки письма.'
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument('--prompt', action='store_true', help='Запросить пароль на один запуск.')

    def handle(self, *args, **options):
        if getattr(settings, 'PORTAL_SQLSERVER_TRIAL', False):
            raise CommandError('Проверка почты отключена в тестовом профиле MSSQL.')
        if options['prompt'] and not sys.stdin.isatty():
            raise CommandError('Для ввода пароля нужна интерактивная консоль.')
        password = getpass('Пароль SMTP: ') if options['prompt'] else settings.EMAIL_HOST_PASSWORD
        if not password:
            raise CommandError('Задайте PORTAL_SMTP_PASSWORD или запустите проверку с --prompt.')
        try:
            with EmailBackend(password=password, use_tls=True, fail_silently=False):
                pass
        except ssl.SSLCertVerificationError:
            raise CommandError('Сертификат SMTP не прошёл проверку. Проверьте имя PORTAL_SMTP_HOST и доверенный центр сертификации.') from None
        except smtplib.SMTPAuthenticationError:
            raise CommandError('Сервер отклонил вход SMTP. Проверьте учётную запись и разрешение SMTP AUTH.') from None
        except smtplib.SMTPNotSupportedError:
            raise CommandError('Сервер не поддерживает STARTTLS или SMTP AUTH. Уточните параметры у администратора почты.') from None
        except (OSError, smtplib.SMTPException, UnicodeError):
            raise CommandError('Не удалось установить защищённое соединение SMTP. Проверьте адрес, порт и настройки TLS.') from None
        self.stdout.write(self.style.SUCCESS('STARTTLS и вход SMTP проверены. Письмо не отправлялось.'))
