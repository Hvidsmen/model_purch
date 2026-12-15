from django.core.management.base import BaseCommand,CommandError
from django.core.exceptions import ValidationError
from admin_motivation.models import ShareholderCalculation,MainCalculationJob
from admin_motivation.services.report_read_models import rebuild


class Command(BaseCommand):
    help='Build indexed SQL report tables from an existing completed snapshot; no DWH or premium recalculation.'

    def add_arguments(self,parser):
        parser.add_argument('--status', action='store_true', help='Проверить заполнение без изменения данных.')
        choice=parser.add_mutually_exclusive_group(required=True)
        choice.add_argument('--run',dest='run_id')
        choice.add_argument('--catalog-2026', action='store_true', help='Расчёт, отображаемый в каталоге отчётов 2026.')
        choice.add_argument('--latest',action='store_true')

    def handle(self,*args,**options):
        if options['catalog_2026']:
            from admin_motivation.report_check import catalog_runs
            run = catalog_runs().first()
        elif options['latest']:
            job=MainCalculationJob.objects.select_related('last_run').filter(pk=1,last_run__state='completed').first()
            run=job.last_run if job else ShareholderCalculation.objects.filter(state='completed').order_by('-completed_at','-pk').first()
        else:
            try:run=ShareholderCalculation.objects.filter(pk=options['run_id']).first()
            except (ValidationError,ValueError):raise CommandError('Некорректный идентификатор расчёта.')
        if run is None:raise CommandError('Завершённый расчёт не найден.')
        if options['status']:
            from django.db import connection
            from django.db.models import Count
            from admin_motivation import models
            from admin_motivation.services import report_read_models, coefficient_report_store
            self.stdout.write(f'{run.pk} • {connection.vendor} • {run.state} • {run.scenario}')
            self.stdout.write(f'Индексированные таблицы: {report_read_models.ready(run)}')
            self.stdout.write(f'Версия числовых полей: {run.metadata.get("report_metrics_version", "—")}')
            self.stdout.write(f'Коэффициенты: {coefficient_report_store.ready(run)}')
            self.stdout.write(f'Итоги периодов: {run.metadata.get("period_facts_version","—")}')
            for name in ('Period', 'Premium', 'Forecast', 'Annual', 'Deal', 'Execution', 'Partner'):
                model = getattr(models, 'Shareholder'+name+'Read')
                rows = model.objects.filter(calculation=run)
                if name == 'Annual':
                    rows = rows.filter(dataset__startswith='annual_')
                if hasattr(model, 'metrics_ready'):
                    result = rows.aggregate(total=Count('pk'), prepared=Count('metrics_ready'))
                    self.stdout.write(f'{name}: {result["prepared"]} / {result["total"]} строк с числовыми полями')
                else:
                    self.stdout.write(f'{name}: {rows.count()} строк')
            self.stdout.write(f'CoefficientReportSummary: {models.CoefficientReportSummary.objects.filter(calculation=run).count()} строк')
            return
        try:count=rebuild(run)
        except ValidationError as error:raise CommandError(str(error))
        self.stdout.write(self.style.SUCCESS(f'Готовы отчётные SQL-таблицы: {run.pk}; исходных строк: {count}. Премии не пересчитывались.'))
