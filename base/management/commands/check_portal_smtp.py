import sys
from getpass import getpass

from django.conf import settings
from portal.smtp import check_login, MailError
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = 'Проверить выбранный режим и вход на SMTP без отправки письма.'
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument('--prompt', action='store_true', help='Запросить пароль на один запуск.')

    def handle(self, *args, **options):
        if getattr(settings, 'PORTAL_SQLSERVER_TRIAL', False):
            raise CommandError('Проверка почты отключена в тестовом профиле MSSQL.')
        if options['prompt'] and not sys.stdin.isatty():
            raise CommandError('Для ввода пароля нужна интерактивная консоль.')
        password = getpass('Пароль SMTP: ') if options['prompt'] else None
        if options['prompt'] and not password:
            raise CommandError('Введите пароль SMTP.')
        try:
            mode = check_login(password)
        except MailError as exc:
            raise CommandError(str(exc)) from None
        self.stdout.write(self.style.SUCCESS(f'{mode} · Вход SMTP проверен. Письмо не отправлялось.'))
