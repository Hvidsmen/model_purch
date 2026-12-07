import json
from django.core.management.base import BaseCommand,CommandError
from django.core.exceptions import ValidationError
from portal.trial_snapshot_repair import repair_snapshot
from portal.sqlserver_trial_config import redact


class Command(BaseCommand):
    help='Восстановить точность дат и пропущенные справочные связи только в тестовой базе из SQLite-копии.'
    def handle(self,*args,**options):
        try:
            report=repair_snapshot()
            self.stdout.write(json.dumps(report,ensure_ascii=False,indent=2))
            self.stdout.write('Исправления применены. Требуется повторная полная сверка и probe.')
        except ValidationError as error:raise CommandError(' '.join(error.messages)) from None
        except Exception as error:raise CommandError(redact(error)) from None
