from django.core.management.base import BaseCommand,CommandError
from django.core.exceptions import ValidationError
from admin_motivation.models import ShareholderCalculation,MainCalculationJob
from admin_motivation.services.coefficient_report_store import build
from admin_motivation.services.report_read_models import ready


class Command(BaseCommand):
    help='Подготовить компактный отчёт коэффициентов из сохранённых данных без пересчёта премий.'

    def add_arguments(self,parser):
        choice=parser.add_mutually_exclusive_group(required=True)
        choice.add_argument('--latest',action='store_true')
        choice.add_argument('--run',dest='run_id')

    def handle(self,*args,**options):
        if options['latest']:
            job=MainCalculationJob.objects.select_related('last_run').filter(pk=1,last_run__state='completed').first()
            run=job.last_run if job else ShareholderCalculation.objects.filter(state='completed').order_by('-completed_at','-pk').first()
        else:
            try:run=ShareholderCalculation.objects.filter(pk=options['run_id']).first()
            except (ValueError,ValidationError):raise CommandError('Некорректный идентификатор расчёта.')
        if run is None or run.state!='completed':raise CommandError('Завершённый расчёт не найден.')
        if not ready(run):raise CommandError('Сначала подготовьте отчётные таблицы: build_report_read_models --run '+str(run.pk))
        self.stdout.write('Подготовка компактной таблицы коэффициентов…')
        try:count=build(run)
        except ValidationError as error:raise CommandError(str(error))
        self.stdout.write(self.style.SUCCESS(f'Готово: {count} таблиц сотрудников/валют. Начисления не пересчитывались.'))
