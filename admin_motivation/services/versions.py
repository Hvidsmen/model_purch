"""Dated global coefficients; copy a complete version and freeze its predecessor."""
from ..models import CuratorCoefficient
from zoneinfo import ZoneInfo
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from ..models import DiscountSegment, GlobalCoeff, GlobalCoeffVersion, SubdivisionCoeff, SubdivisionManagerCoeff, KindManagerCoeff, GlobalDirectorCoeff, SubdivisionDirectorCoeff


def today():
    return timezone.now().astimezone(ZoneInfo('Europe/Moscow')).date()


def latest_version():
    return GlobalCoeffVersion.objects.exclude(status='superseded').order_by('-pk').first()


def effective_version(on_date=None):
    return GlobalCoeffVersion.objects.filter(status='approved', effective_from__lte=on_date or today()).order_by('-effective_from', '-pk').first()


def effective_coefficients(on_date=None):
    return GlobalCoeff.objects.filter(version=effective_version(on_date))


def create_version(effective_from, title='', source_version=None, allow_overwrite=False, fallback_variation=None, *, copy_source_id=None):
    with transaction.atomic():
        latest = GlobalCoeffVersion.objects.select_for_update().exclude(status='superseded').order_by('-pk').first()
        if latest and latest.status in ('finance_review', 'director_review'):
            raise ValidationError('Набор находится на проверке. Сначала завершите проверку или верните его в черновик.')
        if latest and source_version != latest.pk:
            raise ValidationError('Появилась новая версия. Обновите страницу перед созданием следующей.')
        source = latest
        if copy_source_id is not None:
            source = GlobalCoeffVersion.objects.select_for_update().get(pk=copy_source_id)
            if source.status in ('finance_review', 'director_review'):
                raise ValidationError('Нельзя копировать набор, находящийся на проверке.')
        version = GlobalCoeffVersion(effective_from=effective_from, title=title, fallback_variation=(source.fallback_variation if source else '') if fallback_variation is None else fallback_variation)
        if source:version.payout_threshold=source.payout_threshold
        version._allow_overwrite = allow_overwrite
        from copy import deepcopy
        version.planning_rules=deepcopy(source.planning_rules) if source else []
        version.individual_rules=deepcopy(source.individual_rules) if source else []
        version.save()
        if source:
            GlobalCoeff.objects.bulk_create([
                GlobalCoeff(version=version, goods_id=c.goods_id, type_coeff_id=c.type_coeff_id, segment_id=c.segment_id,
                            motivation_coeff=c.motivation_coeff, manager_coeff=c.manager_coeff,
                            variation_calculate_id=c.variation_calculate_id)
                for c in source.coefficients.all()
            ])
            SubdivisionManagerCoeff.objects.bulk_create([
                SubdivisionManagerCoeff(version=version, subdivision_id=c.subdivision_id, kind_id=c.kind_id, coeff=c.coeff)
                for c in source.manager_coefficients.all()
            ])
            for model in (GlobalDirectorCoeff, SubdivisionDirectorCoeff, CuratorCoefficient):
                scope_fields = ['subdivision_id', 'employee_id'] if model in (SubdivisionDirectorCoeff,CuratorCoefficient) else []
                rows=model.objects.filter(version=source)
                if model is not GlobalDirectorCoeff and copy_source_id is None:
                    from .coefficient_matrix_scope import goods_ids
                    rows=rows.filter(goods_id__in=goods_ids(version))
                model.objects.bulk_create([model(version=version, goods_id=row.goods_id, variation_calculate_id=row.variation_calculate_id,
                    **{field: getattr(row, field) for field in scope_fields},
                    **{f'k{i}': getattr(row, f'k{i}') for i in range(5)})
                    for row in rows])
            from .coefficient_matrix_scope import goods_ids
            allowed_goods=goods_ids(version) if copy_source_id is None else None
            SubdivisionCoeff.objects.bulk_create([
                SubdivisionCoeff(version=version, subdivision_id=c.subdivision_id, goods_id=c.goods_id,
                                 type_coeff_id=c.type_coeff_id, segment_id=c.segment_id,
                                 motivation_coeff=c.motivation_coeff, manager_coeff=c.manager_coeff,
                                 variation_calculate_id=c.variation_calculate_id)
                for c in (source.subdivision_coefficients.filter(goods_id__in=allowed_goods) if allowed_goods is not None else source.subdivision_coefficients.all())
            ])
        if source:
            DiscountSegment.objects.bulk_create([DiscountSegment(version=version, type_discount=row.type_discount, **{f'o{i}': getattr(row, f'o{i}') for i in range(5)}) for row in source.discount_segments.all()])
        return version


@transaction.atomic
def apply_to_subdivisions(version, subdivisions, groups=None, employee=None, employees_by_subdivision=None, user=None, goods_ids=None):
    from base.access import can_access
    if version.status in ('finance_review', 'director_review'):
        raise ValidationError('Набор на проверке закрыт для изменений.')
    historical = not version.is_editable
    if historical and not (user and can_access(user, 'motivation_admin')):
        raise ValidationError('Историческая версия доступна только для просмотра.')
    from .coefficient_groups import selected_groups
    from ..models import TypeCoeff
    selected = selected_groups(groups)
    names = {'policies': 'политики', 'sales': 'продажи'}
    type_ids = [kind.pk for kind in TypeCoeff.objects.all() if kind.type_coeff_name.strip().casefold() in {names[group] for group in selected if group in names}]
    product_filter = {}
    if goods_ids is not None:
        try:
            goods_ids = set(int(pk) for pk in goods_ids)
        except (ValueError, TypeError):
            raise ValidationError('Некорректный выбор товаров.')
        if not goods_ids:
            raise ValidationError('Отметьте товары для копирования в первом столбце таблицы.')
        product_filter = {'goods_id__in': goods_ids}
        # Validate all sources before replacing any target coefficients.
        for kind_id in type_ids:
            available = set(version.coefficients.filter(type_coeff_id=kind_id, **product_filter).values_list('goods_id', flat=True))
            if available != goods_ids:
                raise ValidationError('Для выбранных товаров нет ставок одной из выбранных групп. Копирование отменено.')
        if 'directors' in selected:
            from ..models import GlobalDirectorCoeff
            available = set(GlobalDirectorCoeff.objects.filter(version=version, **product_filter).values_list('goods_id', flat=True))
            if available != goods_ids:
                raise ValidationError('Для выбранных товаров нет глобальных ставок директоров. Копирование отменено.')
    subdivisions = list(subdivisions)
    recipients = {}
    skipped = []
    if 'directors' in selected:
        for sub in subdivisions:
            recipients[sub.pk] = list(employees_by_subdivision.get(sub.pk, [])) if employees_by_subdivision is not None else ([employee] if employee else [])
            if employees_by_subdivision is not None and not recipients[sub.pk] and not sub.directors.filter(is_archived=False).exists():
                skipped.append(str(sub))
                continue
            if not recipients[sub.pk] or any(not item.subdivisions.filter(pk=sub.pk).exists() for item in recipients[sub.pk]):
                raise ValidationError(f'Выберите директоров, привязанных к филиалу {sub}.')
        if not type_ids and not any(recipients.values()):
            raise ValidationError('В выбранных подразделениях нет директоров для копирования. Добавьте их в справочник или выберите другие подразделения.')
    if historical:
        from .historical_global_copy import copy_to_branches
        copy_to_branches(version, subdivisions, type_ids, recipients, user, goods_ids=goods_ids)
        return skipped
    for sub in subdivisions:
        if type_ids:
            for kind in KindManagerCoeff.objects.all():
                SubdivisionManagerCoeff.objects.get_or_create(version=version, subdivision=sub, kind=kind, defaults={'coeff': 1})
            # Replace only selected groups. Other groups and employees retain their values.
            SubdivisionCoeff.objects.filter(version=version, subdivision=sub, type_coeff_id__in=type_ids, **product_filter).delete()
            SubdivisionCoeff.objects.bulk_create([
                SubdivisionCoeff(version=version, subdivision=sub, goods_id=c.goods_id, type_coeff_id=c.type_coeff_id, segment_id=c.segment_id,
                                 motivation_coeff=c.motivation_coeff, manager_coeff=c.manager_coeff,
                                 variation_calculate_id=c.variation_calculate_id)
                for c in version.coefficients.filter(type_coeff_id__in=type_ids, **product_filter)
            ])
        if 'directors' in selected:
            from .directors import copy_directors
            for recipient in recipients[sub.pk]:
                copy_directors(version.pk, subdivision=sub, employee=recipient, from_global=True, goods_ids=goods_ids)
    return skipped


@transaction.atomic
def delete_draft(version_id):
    """Remove only an unused draft and its copied coefficients; retain history."""
    from datetime import date
    from django.db import models
    from django.db.models.deletion import ProtectedError
    # Same lock order as approval and creation to prevent a concurrent approval.
    versions = list(GlobalCoeffVersion.objects.select_for_update().order_by('pk'))
    version = next((item for item in versions if item.pk == version_id), None)
    if version is None:
        raise ValidationError('Версия уже удалена. Обновите страницу.')
    if version.status != GlobalCoeffVersion.Status.DRAFT:
        raise ValidationError('Удалить можно только черновик. Утверждённые и архивные версии сохраняются в истории.')
    if version.effective_from == date(2001, 1, 1):
        raise ValidationError('Исходная версия с 01.01.2001 должна сохраняться.')
    # Bypass edit-only guards for older drafts, after locking and checking status.
    # All deletions roll back if a protected result/baseline still references it.
    try:
        models.QuerySet.delete(version.discount_segments.all())
        models.QuerySet.delete(version.coefficients.all())
        models.QuerySet.delete(version.subdivision_coefficients.all())
        models.QuerySet.delete(version.manager_coefficients.all())
        models.QuerySet.delete(GlobalDirectorCoeff.objects.filter(version=version))
        models.QuerySet.delete(CuratorCoefficient.objects.filter(version=version))
        models.QuerySet.delete(SubdivisionDirectorCoeff.objects.filter(version=version))
        models.QuerySet.delete(GlobalCoeffVersion.objects.filter(pk=version.pk))
    except ProtectedError:
        raise ValidationError('Версия используется в результатах расчёта, проверках, утверждениях или истории копирования. Удаление запрещено.')
    return latest_version()


@transaction.atomic
def copy_from_version(destination_id, source_id, subdivision=None, employee=None):
    versions = list(GlobalCoeffVersion.objects.select_for_update().order_by('pk'))
    destination = next((v for v in versions if v.pk == destination_id), None)
    source = next((v for v in versions if v.pk == source_id), None)
    latest = next((v for v in reversed(versions) if v.status != 'superseded'), None)
    if not destination or destination.status != 'draft' or destination.pk != latest.pk:
        raise ValidationError('Копировать можно только в последний черновик.')
    if not source or source.pk == destination.pk:
        raise ValidationError('Выберите другую существующую версию.')
    model = SubdivisionCoeff if subdivision else GlobalCoeff
    scope = {'subdivision': subdivision} if subdivision else {}
    rows = list(model.objects.filter(version=source, **scope))
    director_model = SubdivisionDirectorCoeff if subdivision else GlobalDirectorCoeff
    director_scope = {'subdivision': subdivision, 'employee': employee} if subdivision else {}
    if subdivision and employee and not employee.subdivisions.filter(pk=subdivision.pk).exists():
        raise ValidationError('Сотрудник должен быть привязан к выбранному филиалу.')
    directors = list(director_model.objects.filter(version=source, **director_scope)) if not subdivision or employee else []
    if not rows and not directors:
        raise ValidationError('В выбранной версии нет коэффициентов для этой страницы.')
    from .coefficient_matrix_scope import replacing_globals
    with replacing_globals():
        model.objects.filter(version=destination, **scope).delete()
        model.objects.bulk_create([model(version=destination, **scope, goods_id=c.goods_id,
            type_coeff_id=c.type_coeff_id, segment_id=c.segment_id,
            motivation_coeff=c.motivation_coeff, manager_coeff=c.manager_coeff,
            variation_calculate_id=c.variation_calculate_id) for c in rows])
        if not subdivision or employee:
            director_model.objects.filter(version=destination, **director_scope).delete()
            director_model.objects.bulk_create([director_model(version=destination, goods_id=row.goods_id, variation_calculate_id=row.variation_calculate_id, **director_scope,
                **{f'k{i}': getattr(row, f'k{i}') for i in range(5)}) for row in directors])
    if subdivision:
        managers = list(SubdivisionManagerCoeff.objects.filter(version=source, subdivision=subdivision))
        SubdivisionManagerCoeff.objects.filter(version=destination, subdivision=subdivision).delete()
        SubdivisionManagerCoeff.objects.bulk_create([SubdivisionManagerCoeff(version=destination,
            subdivision=subdivision, kind_id=c.kind_id, coeff=c.coeff) for c in managers])
    return len(rows) + 5 * len(directors)


@transaction.atomic
def restore_as_draft(actor, version_id, revision, latest_id):
    """Resume a saved reserve through a full copy; never rewrite either version."""
    from base.access import can_access
    from django.core.exceptions import PermissionDenied
    from ..models import CoefficientEditLog
    if not can_access(actor, 'motivation_editor'):
        raise PermissionDenied
    versions = list(GlobalCoeffVersion.objects.select_for_update().order_by('pk'))
    source = next((v for v in versions if str(v.pk) == str(version_id)), None)
    latest = next((v for v in reversed(versions) if v.status != 'superseded'), None)
    if not source or not latest or str(latest.pk) != str(latest_id) or str(source.revision) != str(revision):
        raise ValidationError('Версии изменились. Обновите страницу перед возвратом.')
    if source.pk == latest.pk or source.status in ('finance_review', 'director_review'):
        raise ValidationError('Выберите сохранённую предыдущую версию, не находящуюся на проверке.')
    result = create_version(source.effective_from, (source.title[:220] + ' · возврат'), latest.pk,
                            allow_overwrite=True, copy_source_id=source.pk)
    result.refresh_from_db()
    CoefficientEditLog.objects.create(version=result, actor=actor,
        actor_label=(actor.get_full_name() or actor.get_username())[:255],
        scope_label='Возврат сохранённой версии в работу', revision_before=0,
        revision_after=result.revision, changed_count=1,
        changes=[{'field':'version_source','before':None,'after':{'id':source.pk,'revision':source.revision}}])
    return result
