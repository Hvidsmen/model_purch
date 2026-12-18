import logging
from zoneinfo import ZoneInfo
from decimal import Decimal
from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core import signing
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.utils import timezone
from django.views.decorators.http import require_http_methods
from base.access import can_access, role_for, MOTIVATION_VIEWER, FINANCIER
from .models import Subdivision, GlobalCoeffVersion, MotivationCalculationSchedule, SubdivisionMergeLog, SalesPlanScenario
from .services import calculation_jobs, subdivision_merge

logger = logging.getLogger(__name__)


def loaded_plan_versions():
    versions = {}
    plans = SalesPlanScenario.objects.filter(is_deleted=False, loaded_at__isnull=False).exclude(source_version='').order_by('title', 'pk')
    for source, title in plans.values_list('source_version', 'title'):
        versions.setdefault(source, []).append(title)
    return versions


class PreparationScheduleForm(forms.Form):
    time=forms.TimeField(label='Время подготовки · МСК',widget=forms.TimeInput(format='%H:%M',attrs={'type':'time','required':True}),input_formats=['%H:%M'])
    enabled=forms.BooleanField(label='Ежедневная подготовка включена',required=False)


class JobForm(forms.ModelForm):
    mode = forms.ChoiceField(label='Расписание',choices=[('manual','Только вручную'),('daily','После успешной ежедневной подготовки'),('once','Однократно')])
    variant = forms.ChoiceField(label='Вариант расчёта', choices=[('main', 'Д-Москва 2026 · IV квартал и год'), ('all_2026', 'Все кварталы 2026')], required=False, initial='main')

    def clean_payout_threshold(self):
        return self.instance.payout_threshold if self.instance.pk else Decimal('0.8')

    def clean_variant(self):
        return self.cleaned_data.get('variant') or 'main'

    payout_threshold = forms.DecimalField(label='Порог выполнения плана для выплаты', min_value=0, max_value=1, max_digits=9, decimal_places=8, initial='0.8', help_text='Коэффициент: 0,8 = 80%. Это порог выплаты, а не квартальная доля.')
    fact_year = forms.IntegerField(label='Год факта', min_value=2025, max_value=9998, help_text='Общий набор факта подготавливается с 2025 года.')
    plan_version = forms.ChoiceField(label='Загруженная версия плана продаж')
    quarter_share = forms.DecimalField(label='Квартальная доля, %', min_value=0, max_value=100, max_digits=9, decimal_places=6, initial=80)
    year_share = forms.DecimalField(label='Годовая доля, %', min_value=0, max_value=100, max_digits=9, decimal_places=6, initial=20)
    run_at = forms.DateTimeField(label='Однократный запуск · дата и время (Москва)', required=False,
                                 widget=forms.DateTimeInput(attrs={'type': 'datetime-local'}, format='%Y-%m-%dT%H:%M'))
    class Meta:
        model = MotivationCalculationSchedule
        fields = ['name', 'variant', 'fact_year', 'plan_version', 'quarter_share', 'year_share', 'payout_threshold', 'mode', 'run_at', 'enabled']

    def __init__(self, *args, **kwargs):
        versions = kwargs.pop('plan_versions', None)
        main_only = kwargs.pop('main_only', False)
        super().__init__(*args, **kwargs)
        self.fields['payout_threshold'].widget=forms.HiddenInput()
        self.fields['payout_threshold'].required=False
        if main_only:
            self.fields['variant'].choices = [('main', 'Д-Москва 2026 · IV квартал и год')]
            self.fields['variant'].initial = 'main'
        if versions is None:
            versions = loaded_plan_versions()
        self.fields['plan_version'].choices = [('', 'Выберите загруженную версию плана')] + [
            (version, f"{' / '.join(titles)} · {version}") for version, titles in versions.items()]
        if not versions:
            self.fields['plan_version'].help_text = 'Сначала загрузите план в разделе «Планы продаж».'
        elif self.instance.plan_version and self.instance.plan_version not in versions:
            self.fields['plan_version'].help_text = 'Сохранённой версии нет среди загруженных планов. Загрузите её или выберите другую.'

    def clean_run_at(self):
        value = self.cleaned_data['run_at']
        if value:
            return value.replace(tzinfo=ZoneInfo('Europe/Moscow'))
        return value

    def clean(self):
        values = super().clean()
        if values.get('enabled') and values.get('mode') == 'once' and not values.get('run_at'):
            self.add_error('run_at', 'Укажите дату и время запуска.')
        if values.get('enabled') and values.get('mode') == 'once' and values.get('run_at') and values['run_at'] <= timezone.now():
            self.add_error('run_at', 'Однократный запуск должен быть в будущем.')
        if values.get('quarter_share') is not None and values.get('year_share') is not None and values['quarter_share'] + values['year_share'] != 100:
            self.add_error(None, 'Квартальная и годовая доли должны в сумме составлять 100%.')
        if values.get('variant') == 'main' and values.get('fact_year') != 2026:
            self.add_error('fact_year','Расчёт Д-Москва доступен только за 2026 год.')
        if values.get('variant') == 'all_2026' and values.get('fact_year') != 2026:
            self.add_error('fact_year', 'Дополнительный вариант рассчитывается только за 2026 год.')
        return values


def admin_required(request):
    if not can_access(request.user, 'motivation_admin') and not (role_for(request.user, 'motivation') in (MOTIVATION_VIEWER, FINANCIER) and request.method in ('GET','HEAD','OPTIONS')):
        raise PermissionDenied


@require_http_methods(['GET', 'POST'])
def calculations(request):
    admin_required(request)
    from .models import MainCalculationJob
    from .main_job_forms import MainJobForm
    from .services import main_calculation_job
    main_job=MainCalculationJob.objects.select_related('source_job','last_run').filter(pk=1).first() or MainCalculationJob(pk=1)
    main_form=MainJobForm(instance=main_job,auto_id="main_job_%s")
    main_action=request.POST.get('action','')
    if request.method == 'POST' and main_action == 'recover_main_job':
        from .services.main_worker import recover
        if not can_access(request.user, 'motivation_admin'):
            raise PermissionDenied
        if main_job.last_run_id and request.POST.get('run_id') == str(main_job.last_run_id) and recover(main_job.last_run, legacy=True):
            messages.success(request, 'Процесс отсутствует. Запуск отмечен прерванным. Можно запустить расчёт заново.')
        else:
            messages.warning(request, 'Отсутствие процесса не подтверждено или запуск изменился. Статус сохранён.')
        return redirect(reverse('motivation_main_calculations')+'?year=2026')
    if request.method=='POST' and main_action in ('save_main_job','run_main_job'):
        try:
            if main_action=='run_main_job':
                run=main_calculation_job.start(user=request.user)
                messages.success(request,'Основной расчёт запущен. Статус и история обновляются в его карточке.')
                return redirect(reverse('motivation_main_calculations')+'?year=2026')
            main_form=MainJobForm(request.POST,instance=main_job,auto_id="main_job_%s")
            if main_form.is_valid():
                main_calculation_job.save(main_form,request.user)
                messages.success(request,'Параметры основного задания сохранены. Источник всех кварталов установлен.')
                return redirect(reverse('motivation_main_calculations')+'?year=2026')
        except ValidationError as error:
            main_form.add_error(None,error)
        except Exception as error:
            from uuid import uuid4
            reference=uuid4().hex[:12]
            logger.exception('Main calculation job failed [%s]',reference)
            main_form.add_error(None,calculation_jobs.failure_message(error,reference))
    if request.method == 'POST' and request.POST.get('action') == 'prepare_sales':
        from .services import prepared_sales
        try:
            prepared_sales.start()
            messages.success(request, 'Запущена только подготовка факта. Расчёт можно запустить отдельно; ежедневная цепочка работает по сохранённому расписанию.')
        except prepared_sales.PreparationBusy as exc:
            messages.info(request,str(exc))
        except Exception as exc:
            from uuid import uuid4
            reference=uuid4().hex[:12]
            logger.exception('Prepared sales start failed [%s]',reference)
            messages.error(request, calculation_jobs.failure_message(exc,reference))
        return redirect('motivation_calculations')
    preparation_form=PreparationScheduleForm(initial={'time':'09:00','enabled':True})
    if request.method=='POST' and request.POST.get('action')=='save_preparation_schedule':
        preparation_form=PreparationScheduleForm(request.POST)
        if preparation_form.is_valid():
            from .services import preparation_schedule
            try:
                preparation_schedule.save(preparation_form.cleaned_data['time'],preparation_form.cleaned_data['enabled'])
                messages.success(request,'Расписание подготовки сохранено. Ежедневные расчёты запускаются после её успешного завершения.')
                return redirect('motivation_calculations')
            except Exception as exc:
                from uuid import uuid4
                reference=uuid4().hex[:12]
                logger.exception('Preparation schedule save failed [%s]',reference)
                preparation_form.add_error(None,calculation_jobs.failure_message(exc,reference))
    plan_versions = loaded_plan_versions()
    form = JobForm(plan_versions=plan_versions, main_only=True)
    edited_job_id = None
    if request.method == 'POST' and request.POST.get('action') not in ('save_preparation_schedule','save_main_job','run_main_job'):
        job = get_object_or_404(MotivationCalculationSchedule.objects.filter(variant='main'), pk=request.POST['job']) if request.POST.get('job') else None
        edited_job_id = job.pk if job else None
        try:
            if request.POST.get('action') == 'run' and job:
                calculation_jobs.start_job(job)
                job.synced, job.error = True, ''
                job.save(update_fields=['synced', 'error'])
                messages.success(request, 'Запуск задания принят сервером расчёта. Дождитесь статуса «Завершено», затем откройте результат. Статус обновляется автоматически.')
                return redirect('motivation_calculations')
            form = JobForm(request.POST, instance=job, auto_id=f'job_{job.pk}_%s' if job else 'id_%s', plan_versions=plan_versions, main_only=True)
            if form.is_valid():
                job = form.save(commit=False)
                calculation_jobs.sync_job(job)
                job.synced, job.error = True, ''
                job.save()
                messages.success(request, 'Параметры задания сохранены и переданы серверу расчёта. Для ручного расчёта нажмите «Запустить сейчас»; для автоматического проверьте расписание.')
                return redirect('motivation_calculations')
        except Exception as error:
            from uuid import uuid4
            reference = uuid4().hex[:12]
            text = calculation_jobs.failure_message(error, reference)
            logger.exception('Motivation calculation job operation failed [%s]', reference)
            if job and job.pk:
                job.synced, job.error = False, text
                job.save(update_fields=['synced', 'error'])
            messages.error(request, text)
    jobs = list(MotivationCalculationSchedule.objects.filter(variant='main').order_by('pk'))
    approved = GlobalCoeffVersion.objects.filter(status='approved').order_by('-effective_from', '-pk').first()
    # Keep the landing page independent of coefficient volume and plan lines.
    plan_ids = {}
    for source, pk in SalesPlanScenario.objects.filter(is_deleted=False, loaded_at__isnull=False).order_by('-loaded_at', '-pk').values_list('source_version', 'pk'):
        plan_ids.setdefault(source, pk)
    for job in jobs:
        job.coverage_version = approved
        job.coverage_plan_id = plan_ids.get(job.plan_version)
        job.edit_form = form if edited_job_id == job.pk and form.is_bound else JobForm(instance=job, auto_id=f'job_{job.pk}_%s', plan_versions=plan_versions, main_only=True)
        job.edit_open = bool(edited_job_id == job.pk)
        if job.run_at:
            job.edit_form.initial['run_at'] = job.run_at.astimezone(ZoneInfo('Europe/Moscow')).replace(tzinfo=None)
        if job.mode=='daily' and job.enabled:
            job.next_run_label='После успешной подготовки факта'
        elif job.mode=='manual' or not job.enabled or not job.run_at:
            job.next_run_label='Только вручную' if job.mode=='manual' else 'Автозапуск отключён'
        else:
            job.next_run_label=job.run_at.astimezone(ZoneInfo('Europe/Moscow')).strftime('%d.%m.%Y %H:%M') if job.run_at>timezone.now() else 'Время прошло · проверьте историю'
        job.current_status = 'Проверка статуса…' if job.synced else 'Не синхронизировано'
    from .models import StaffPlanCalculation
    from .staff_plan_views import RunForm as Plan2027Form
    plan2027_history=list(StaffPlanCalculation.objects.select_related('plan','version').defer('result').order_by('-created_at','-pk')[:20])
    plan2027_latest=plan2027_history[0] if plan2027_history else None
    plan2027_initial={}
    if plan2027_latest:
        plan2027_initial={'plan':plan2027_latest.plan_id,'version':plan2027_latest.version_id,
            'quarter_share':plan2027_latest.inputs.get('quarter_share',80),
            'usd_rub':plan2027_latest.inputs.get('usd_rub')}
    plan2027_form=Plan2027Form(initial=plan2027_initial,auto_id='plan2027_%s')
    from .services.main_quarter_mode import enabled as main_all_quarters
    return render(request, 'admin_motivation/calculations.html', {'plan2027_form':plan2027_form,'plan2027_latest':plan2027_latest,'plan2027_history':plan2027_history,'main_job':main_job,'main_form':main_form,'main_history':main_job.runs.order_by('-created_at')[:30],'main_all_quarters':main_all_quarters(),'preparation_form':preparation_form,'skip_motivation_workflow': True, 'form': JobForm(plan_versions=plan_versions, main_only=True) if edited_job_id else form, 'jobs': jobs, 'report_subdivisions':Subdivision.objects.all(),'report_subdivision':request.GET.get('subdivision','')})


@never_cache
@require_http_methods(['GET'])
def prepared_sales_monitor(request):
    admin_required(request)
    from .services import prepared_sales
    try:
        return JsonResponse(prepared_sales.monitor())
    except Exception:
        logger.exception('Prepared sales monitoring failed')
        return JsonResponse({'error':'Не удалось проверить подготовку факта. Повторите обновление статуса.'},status=503)


@never_cache
@require_http_methods(['GET'])
def calculation_monitor(request, job_id):
    admin_required(request)
    job = get_object_or_404(MotivationCalculationSchedule, pk=job_id)
    try:
        data = calculation_jobs.monitor(job)
    except Exception:
        logger.exception('SQL Agent monitoring failed for job %s', job.pk)
        return JsonResponse({'error': 'SQL Server недоступен. Автообновление повторит запрос.'}, status=503)
    from .services.execution_tracking import observe
    from .services.workflow import context as workflow_context
    from urllib.parse import urlencode
    execution = observe(job,persist=False) if role_for(request.user, 'motivation')==MOTIVATION_VIEWER else observe(job)
    light = request.GET.get('light') == '1'
    if light:
        from .models import MotivationExportLog
        state = {'export_current': None, 'exported': MotivationExportLog.objects.only('fingerprint').order_by('-pk').first()}
    else:
        state = workflow_context()
        data['workflow'] = {key:state[key] for key in ('export_current','calculated_current','export_label','calculation_label')}
    if not light and not state.get('main_job_status') and data.get('status') in {'Выполняется','Ожидает запуска','Ошибка'}:
        data['workflow'].update(calculated_current=False,calculation_label=data['status'])
    if execution and execution.state == 'completed' and data.get('status') == 'Завершено':
        params = execution.parameters
        data['report_url'] = reverse('motivation_report',args=['manager-detail']) + '?' + urlencode({'year':params['fact_year'],'job':job.pk,'run':'1',**({'execution':execution.pk} if execution.pk else {})})
        if job.variant == 'all_2026':
            data['report_url'] = reverse('motivation_report_all_2026') + '?run=1'
        rules_current = (params.get('variant') == 'all_2026' and params.get('premium_periods') == list('12345') and params.get('premium_amount_quarters') == [1,2,3,4] and params.get('quarter_catchup') is False) if job.variant == 'all_2026' else (params.get('premium_periods') == ['4','5'] and params.get('quarter_catchup') is False and params.get('premium_amount_quarters') == [4])
        data['execution'] = {'completed':execution.completed_at.astimezone(ZoneInfo('Europe/Moscow')).strftime('%d.%m.%Y %H:%M:%S') if execution.completed_at else '',
            'year':params['fact_year'],'plan':params['plan_version'],
            'pilot_current':rules_current,
            'settings_checked': not light,
            'stale': not (rules_current and state['exported'] and state['exported'].fingerprint==execution.export_snapshot.get('fingerprint') and (light or state['export_current']))}
    else:
        data['report_url'] = None
    data['checked_at'] = timezone.now().astimezone(ZoneInfo('Europe/Moscow')).strftime('%H:%M:%S')
    return JsonResponse(data)


@require_http_methods(['GET', 'POST'])
def merge_subdivisions(request):
    admin_required(request)
    data = request.POST if request.method == 'POST' else request.GET
    info, errors, preview_token = None, [], None
    source_ids = sorted(set(data.getlist('source')))
    priority_source = data.get('priority_source') or (source_ids[0] if len(source_ids) == 1 else '')
    selected = data.get('version') or GlobalCoeffVersion.objects.exclude(status='superseded').order_by('-pk').values_list('pk', flat=True).first()

    def selection():
        return [source_ids, str(data.get('target')), str(selected), data.get('policy'), priority_source if data.get('policy') == 'source' else '']

    if request.method == 'POST':
        try:
            if data.get('action') == 'sync_sql':
                calculation_jobs.sync_merge_configuration()
                messages.success(request, 'Объединение и утверждённые коэффициенты синхронизированы с SQL Server. Запускайте расчёт из административного раздела портала.')
                return redirect('motivation_subdivision_merge')
            info = subdivision_merge.preview_many(source_ids, data.get('target'), selected)
            if data.get('action') == 'apply':
                if data.get('confirm') != 'yes':
                    raise ValidationError('Подтвердите объединение после проверки предварительного результата.')
                try:
                    reviewed = signing.loads(data.get('preview_token', ''), salt='subdivision-merge-review', max_age=1800)
                except signing.BadSignature:
                    raise ValidationError('Сначала проверьте объединение. Предварительный просмотр действует 30 минут.')
                if reviewed['selection'] != selection():
                    raise ValidationError('Параметры изменились после проверки. Нажмите «Проверить объединение» ещё раз.')
                logs = subdivision_merge.apply_many(source_ids, data.get('target'), selected, data.get('policy'), expected_fingerprint=reviewed['fingerprint'], priority_source_id=priority_source)
                log = logs[0]
                messages.success(request, f'Подразделения объединены под именем «{log.target}». Повторите расчёт планов продаж. Для расчёта MS SQL синхронизируйте настройки кнопкой ниже.')
                return redirect('motivation_subdivision_merge')
            if data.get('policy') not in ('source', 'target'):
                raise ValidationError('Выберите приоритет коэффициентов перед проверкой.')
            if data.get('policy') == 'source' and priority_source not in source_ids:
                raise ValidationError('Выберите присоединяемое подразделение с приоритетом коэффициентов.')
            preview_token = signing.dumps({'selection': selection(), 'fingerprint': info['fingerprint']}, salt='subdivision-merge-review')
        except (ValidationError, Subdivision.DoesNotExist, ValueError, TypeError) as error:
            errors = error.messages if isinstance(error, ValidationError) else ['Проверьте выбранные подразделения и версию.']
        except Exception:
            logger.exception('Subdivision merge failed')
            errors = ['Не удалось выполнить действие. Проверьте настройки SQL Server и журнал сервера.']
    branches = list(Subdivision.objects.order_by('subdivision_key'))
    pair_source = next((branch for branch in branches if branch.subdivision_key.strip().casefold() == 'термотрейд'), None)
    pair_target = next((branch for branch in branches if branch.subdivision_key.strip().casefold() == 'д-москва'), None)
    return render(request, 'admin_motivation/subdivision_merge.html', {
        'branches': branches, 'pair_source': pair_source, 'pair_target': pair_target, 'versions': GlobalCoeffVersion.objects.exclude(status='superseded').order_by('-pk'),
        'selected_version': str(selected), 'values': data, 'selected_sources': source_ids, 'priority_source': priority_source, 'preview': info if preview_token else None, 'preview_token': preview_token, 'errors': errors,
        'logs': SubdivisionMergeLog.objects.select_related('source', 'target', 'version').order_by('-pk')[:20]})


@require_http_methods(['POST'])
def reopen_coefficient_version(request):
    admin_required(request)
    from .services.version_reopen import reopen_version
    try:
        if request.POST.get('confirm') != 'yes':
            raise ValidationError('Подтвердите возврат версии в черновик.')
        version = reopen_version(request.user, request.POST.get('version'), request.POST.get('revision'), request.POST.get('reason', ''))
        messages.success(request, 'Версия возвращена в черновик. Прежние значения сохранены в журнале возвратов. Уже выполненные расчёты и MS SQL автоматически не изменены: после исправлений утвердите версию, повторите выгрузку и расчёт.')
        return redirect(reverse('global_coeff_admin_motivation') + f'?version={version.pk}')
    except (ValidationError, ValueError, TypeError) as error:
        messages.error(request, ' '.join(error.messages) if isinstance(error, ValidationError) else 'Проверьте выбранную версию.')
        return redirect(reverse('global_coeff_admin_motivation'))


@require_http_methods(['POST'])
def bulk_coefficient_formula(request):
    from base.access import motivation_editor_required
    motivation_editor_required(request)
    from .services.bulk_formula import apply_formula, preview_formula
    from django.core import signing
    from hashlib import sha256
    import json
    data=request.POST
    review_data={key:sorted(data.getlist(key)) for key in ('version','revision','goods','variation','kinds','subdivision','employee')}
    digest=sha256(json.dumps(review_data,sort_keys=True).encode()).hexdigest()
    args=(data.get('version'),data.get('revision'),data.getlist('goods'),data.get('variation'),data.getlist('kinds'))
    kwargs={'subdivision_id':data.get('subdivision') or None,'employee_id':data.get('employee') or None}
    subdivision=data.get('subdivision')
    route=reverse('coeff_subdivisions_admin_motivation',args=[subdivision]) if subdivision and subdivision.isdigit() else reverse('global_coeff_admin_motivation')
    try:
        if data.get('preview')=='1':
            info=preview_formula(*args,**kwargs)
            info['token']=signing.dumps({'digest':digest,'actor':request.user.pk},salt='bulk-formula-review')
            return JsonResponse(info)
        if data.get('review_required')=='yes':
            signed=signing.loads(data.get('review_token',''),salt='bulk-formula-review',max_age=900)
            if signed != {'digest':digest,'actor':request.user.pk}:
                raise ValidationError('Выбор изменился после проверки. Проверьте операцию повторно.')
        goods, count=apply_formula(*args,actor=request.user,**kwargs)
        messages.success(request,f'Формула применена к товарам: {goods}, записей коэффициентов: {count}. Проценты коэффициентов сохранены.')
    except (ValidationError,ValueError,TypeError,signing.BadSignature) as error:
        text=' '.join(error.messages) if isinstance(error,ValidationError) else 'Проверьте версию, формулу и товары. Повторите предварительную проверку.'
        if data.get('preview')=='1': return JsonResponse({'error':text},status=400)
        messages.error(request,text)
    version=data.get('version','')
    suffix=f'?version={version}' if version.isdigit() else ''
    employee=data.get('employee','')
    if subdivision and employee.isdigit(): suffix+=('&' if suffix else '?')+f'employee={employee}'
    return redirect(route+suffix)


@require_http_methods(['GET'])
def version_reopen_snapshot(request, log_id):
    admin_required(request)
    import json
    from django.http import HttpResponse
    from .models import VersionReopenLog
    log = get_object_or_404(VersionReopenLog, pk=log_id)
    response = HttpResponse(json.dumps(log.snapshot, ensure_ascii=False, indent=2), content_type='application/json; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="version-{log.version_id}-before-reopen-{log.pk}.json"'
    return response


@require_http_methods(['GET'])
def coefficient_edit_log(request, log_id):
    from base.access import motivation_editor_required
    from .models import CoefficientEditLog
    from .services.edit_history import rows
    from django.shortcuts import get_object_or_404
    from django.http import HttpResponse
    import csv
    motivation_editor_required(request)
    log = get_object_or_404(CoefficientEditLog, pk=log_id)
    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="coefficient-changes-{log.pk}.csv"'
    response.write('\ufeff')
    writer = csv.writer(response, delimiter=';')
    writer.writerow(['Дата, МСК', 'Автор', 'Область', 'Версия', 'Товар / настройка', 'Поле', 'Было', 'Стало'])
    from zoneinfo import ZoneInfo
    prefix = [log.created_at.astimezone(ZoneInfo('Europe/Moscow')).strftime('%d.%m.%Y %H:%M:%S'), log.actor_label, log.scope_label, str(log.version)]
    for row in rows(log):
        writer.writerow(["'"+value if value.lstrip().startswith(('=', '+', '-', '@')) else value for value in [*prefix,*row]])
    return response


@never_cache
@require_http_methods(['GET'])
def main_job_monitor(request):
    admin_required(request)
    from .models import MainCalculationJob, ShareholderCalculation
    allowed = can_access(request.user, 'motivation_admin')
    if 'diagnostic' in request.GET:
        from uuid import UUID
        from django.http import Http404, HttpResponse
        from .services.calculation_failure import diagnostic
        if not allowed:
            raise PermissionDenied
        try:
            pk = UUID(request.GET['diagnostic'])
        except ValueError:
            raise Http404
        failed = get_object_or_404(ShareholderCalculation, pk=pk, main_job_id=1,
                                   state='failed', as_of__year=2026)
        response = HttpResponse(diagnostic(failed), content_type='text/plain; charset=utf-8')
        response['Content-Disposition'] = f'attachment; filename="calculation-{pk}.txt"'
        return response
    job=MainCalculationJob.objects.select_related('last_run').filter(pk=1).first() or MainCalculationJob(pk=1)
    run=job.last_run
    now = timezone.now()
    elapsed = idle = None
    if run and run.state in ('queued', 'running'):
        elapsed = max(0, int((now - (run.started_at or run.created_at)).total_seconds()))
        checkpoint = run.metadata.get('progress_at')
        if isinstance(checkpoint, int):
            idle = max(0, int(now.timestamp()) - checkpoint)
    from .services.main_worker import stale, worker_alive
    check = allowed and stale(run)
    return JsonResponse({'recover_id': str(run.pk) if check else None,
        'worker_alive': worker_alive(run) if check else None,
        'worker_pid': run.metadata.get('worker_pid') if check else None,
        'sql_session_id': run.metadata.get('sql_session_id') if check else None,
        'elapsed_seconds': elapsed, 'progress_age_seconds': idle,
        'checked_at': timezone.localtime(now, ZoneInfo('Europe/Moscow')).strftime('%H:%M:%S'),
        'state':run.state if run else 'unconfigured' if not job.owner_id else 'ready',
        'stage':run.stage if run else 'Настройте задание' if not job.owner_id else 'Готов к запуску',
        'history':[{'id':str(r.pk),'state':r.state,'stage':r.stage,'error':r.error,
            'diagnostic':allowed and r.state=='failed',
            'created_at':timezone.localtime(r.created_at,ZoneInfo('Europe/Moscow')).strftime('%d.%m.%Y %H:%M'),
            'url':reverse('motivation_shareholder_report',args=[r.pk,'team'])} for r in job.runs.order_by('-created_at')[:30]]})
