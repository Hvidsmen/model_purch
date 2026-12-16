"""Local workflow state; no SQL connection is made while rendering navigation."""
import hashlib
import json
from ..models import MainCalculationJob
from django.urls import reverse
from ..models import (GlobalCoeffVersion, MotivationExportLog, MotivationExecution,
                      SubdivisionDirectorCoeff, SubdivisionCoeff, Goods, Subdivision, TypeCoeff,
                      SegmentCoeff, VariationCalculate, KindManagerCoeff)


def export_snapshot():
    versions = list(GlobalCoeffVersion.objects.filter(status='approved').order_by('effective_from','pk'))
    good_ids = set(SubdivisionCoeff.objects.filter(version__in=versions).values_list('goods_id',flat=True))
    good_ids.update(SubdivisionDirectorCoeff.objects.filter(version__in=versions).values_list('goods_id',flat=True))
    good_ids.update(pk for version in versions for pk in version.coefficients.values_list('goods_id',flat=True))
    from .subdivision_aliases import rules
    from .subdivision_scope import policy_signature
    from .active_directors import bindings
    payload = {
        'active_directors': bindings(),
        'subdivision_policy': policy_signature(),
        'versions': [{'id':v.pk,'title':v.title,'from':v.effective_from.isoformat(),'revision':v.revision,'payout_threshold':str(v.payout_threshold),'fallback_variation':v.fallback_variation,**({'individual_rules':v.individual_rules} if v.individual_rules else {}),**({'planning_rules':v.planning_rules} if v.planning_rules else {})} for v in versions],
        'aliases': sorted(rules()),
        'goods': list(Goods.objects.filter(pk__in=good_ids).order_by('pk').values('id','goods_key','planning_group_sales','group','brand')),
        'employees': list(SubdivisionDirectorCoeff.objects.filter(version__in=versions).order_by('employee_id').values('employee_id','employee__employee_code','employee__full_name').distinct()),
        'branches': list(Subdivision.all_objects.order_by('pk').values('id','subdivision_key')),
        'types': list(TypeCoeff.objects.order_by('pk').values()),
        'segments': list(SegmentCoeff.objects.order_by('pk').values()),
        'formulas': list(VariationCalculate.objects.order_by('pk').values()),
        'periods': list(KindManagerCoeff.objects.order_by('pk').values()),
    }
    from .curators import snapshot as curator_snapshot
    payload['curators']=curator_snapshot()
    payload['fingerprint'] = hashlib.sha256(json.dumps(payload,sort_keys=True,ensure_ascii=False,default=str).encode()).hexdigest()
    return payload


def context():
    snapshot = export_snapshot()
    exported = MotivationExportLog.objects.order_by('-pk').first()
    current = bool(exported and exported.fingerprint == snapshot['fingerprint'])
    job = MainCalculationJob.objects.select_related('last_run').defer(
        'last_run__metadata', 'last_run__configuration', 'last_run__error'
    ).filter(pk=1).first()
    # Migrations also seed an empty singleton on legacy installations.
    if job and not (job.source_job_id or job.owner_id or job.last_run_id):
        job = None
    if job:
        execution = job.last_run
        calculated_current, label = _main_status(execution, current, exported)
    else:
        execution, calculated_current, label = _legacy_status(snapshot, current)
        if execution:
            label = f'Д-Москва 2026 · {label}'
    if not snapshot['versions']:
        next_label, next_route = 'Настройте и утвердите версию', 'global_coeff_admin_motivation'
    elif not current:
        next_label, next_route = 'Выгрузить утверждённые настройки', 'loader_motive'
    elif not calculated_current:
        next_label, next_route = 'Проверить или запустить основной расчёт', 'motivation_main_calculations'
    else:
        next_label, next_route = 'Открыть отчёты', 'motivation_reports'
    return {'exported':exported,'execution':execution,'export_current':current,
            'calculated_current':calculated_current,'has_approved':bool(snapshot['versions']),
            'next_label':next_label,'next_url':reverse(next_route),
            'export_label':'Выгрузка актуальна' if current else 'Нужна выгрузка' if exported else 'Выгрузка не подтверждена',
            'main_job_status':job is not None, 'calculation_label':label}


def _main_status(run, current, exported):
    # Main snapshots record a cutoff, not the Moscow execution's export fingerprint.
    if not run:
        return False, 'Основной расчёт 2026 ещё не запускали'
    title = f'Основной расчёт {run.as_of.year}'
    if run.is_archived:
        return False, f'{title} · в архиве'
    if run.state != 'completed':
        status = {'queued': 'ожидает запуска', 'running': 'выполняется',
                  'failed': 'ошибка'}.get(run.state, 'не завершён')
        return False, f'{title} · {status}'
    label = f'{title} готов · данные по {run.as_of:%d.%m.%Y}'
    if not current:
        return False, label
    if exported.created_at > (run.started_at or run.created_at):
        return False, label + ' · после запуска была выгрузка'
    return True, label


def _legacy_status(snapshot, current):
    from .calculation_variants import main_runs
    from .main_quarter_mode import periods as main_periods
    execution = main_runs().order_by('-started_at','-pk').first()
    complete = bool(execution and execution.state == 'completed')
    calculated_current = bool(complete and current and execution.export_snapshot.get('fingerprint') == snapshot['fingerprint'] and execution.parameters.get('premium_periods')==list(main_periods()) and execution.parameters.get('quarter_catchup') is False and execution.parameters.get('premium_amount_quarters')==[int(code) for code in main_periods() if code!='5'])
    return execution, calculated_current, ('Расчёт по текущим настройкам' if calculated_current else 'Выполняется' if execution and execution.state=='running' else 'Ошибка расчёта' if execution and execution.state=='failed' else 'Нужен пересчёт' if execution else 'Расчёт не подтверждён')
