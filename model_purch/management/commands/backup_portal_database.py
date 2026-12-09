from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connections
from portal.sqlserver_backups import backup


class Command(BaseCommand):
    help = 'Создать и проверить одну копию рабочего MSSQL, затем удалить прежние копии портала.'

    def handle(self, *args, **options):
        if not getattr(settings, 'PORTAL_APP_SQLSERVER', False) or getattr(settings, 'PORTAL_SQLSERVER_TRIAL', False):
            raise CommandError('Команда доступна только для рабочего профиля MSSQL портала.')
        self.stdout.write('Создание и проверка копии MSSQL. Портал продолжает работать…')
        self.stdout.flush()
        try:
            path = backup(connections['default'], settings.PORTAL_APP_DATABASE)
        except Exception as error:
            raise CommandError('Бекап не завершён. Предыдущая проверенная копия сохраняется; подробности в исходной ошибке.') from error
        self.stdout.write(self.style.SUCCESS('Копия MSSQL проверена: '+path))
