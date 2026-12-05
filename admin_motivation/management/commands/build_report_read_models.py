from django.core.management.base import BaseCommand,CommandError
from django.core.exceptions import ValidationError
from admin_motivation.models import ShareholderCalculation,MainCalculationJob
from admin_motivation.services.report_read_models import rebuild


class Command(BaseCommand):
    help='Build indexed SQL report tables from an existing completed snapshot; no DWH or premium recalculation.'

    def add_arguments(self,parser):
        choice=parser.add_mutually_exclusive_group(required=True)
        choice.add_argument('--run',dest='run_id')
        choice.add_argument('--latest',action='store_true')

    def handle(self,*args,**options):
        if options['latest']:
            job=MainCalculationJob.objects.select_related('last_run').filter(pk=1,last_run__state='completed').first()
            run=job.last_run if job else ShareholderCalculation.objects.filter(state='completed').order_by('-completed_at','-pk').first()
        else:
            try:run=ShareholderCalculation.objects.filter(pk=options['run_id']).first()
            except (ValidationError,ValueError):raise CommandError('Некорректный идентификатор расчёта.')
        if run is None:raise CommandError('Завершённый расчёт не найден.')
        try:count=rebuild(run)
        except ValidationError as error:raise CommandError(str(error))
        self.stdout.write(self.style.SUCCESS(f'Готовы отчётные SQL-таблицы: {run.pk}; исходных строк: {count}. Премии не пересчитывались.'))
