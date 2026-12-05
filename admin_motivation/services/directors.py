from django.core.exceptions import ValidationError
from django.db import transaction
from ..models import GlobalCoeffVersion, GlobalDirectorCoeff, SubdivisionDirectorCoeff

KEYS = [f'k{i}' for i in range(5)]


def lock_editable(version_id):
    versions = list(GlobalCoeffVersion.objects.select_for_update().order_by('pk'))
    latest = next((v for v in reversed(versions) if v.status != 'superseded'), None)
    if not latest or latest.pk != version_id or latest.status != 'draft':
        raise ValidationError('Изменять можно только последний черновик версии.')
    return latest


def copy_rows(source, target_model, version, goods_ids=None, **scope):
    rows = list(source)
    if not rows:
        raise ValidationError('В источнике нет коэффициентов директоров. Текущие настройки сохранены.')
    from .coefficient_matrix_scope import replacing_globals
    with replacing_globals():
        target_model.objects.filter(version=version, **scope, **({"goods_id__in": goods_ids} if goods_ids is not None else {})).delete()
        target_model.objects.bulk_create([target_model(version=version, goods_id=row.goods_id, variation_calculate_id=row.variation_calculate_id,
            **scope, **{key: getattr(row, key) for key in KEYS}) for row in rows])
    return len(rows)


@transaction.atomic
def copy_directors(version_id, source_id=None, subdivision=None, employee=None, from_global=False, goods_ids=None):
    version = lock_editable(version_id)
    model = SubdivisionDirectorCoeff if subdivision else GlobalDirectorCoeff
    scope = {'subdivision': subdivision, 'employee': employee} if subdivision else {}
    if subdivision and (not employee or not employee.subdivisions.filter(pk=subdivision.pk).exists()):
        raise ValidationError('Сотрудник должен быть привязан к выбранному филиалу.')
    if from_global:
        if not subdivision:
            raise ValidationError('Выберите филиал и сотрудника.')
        rows = GlobalDirectorCoeff.objects.filter(version=version)
    else:
        if source_id == version_id or not GlobalCoeffVersion.objects.filter(pk=source_id).exists():
            raise ValidationError('Выберите другую версию-источник.')
        rows = model.objects.filter(version_id=source_id, **scope)
    if goods_ids is not None:
        rows = rows.filter(goods_id__in=goods_ids)
    return copy_rows(rows, model, version, goods_ids=goods_ids, **scope)


@transaction.atomic
def copy_to_employee(version_id, subdivision, source_employee, target_employee):
    version = lock_editable(version_id)
    if not source_employee or source_employee.pk == target_employee.pk:
        raise ValidationError('Выберите другого директора.')
    if not all(employee.subdivisions.filter(pk=subdivision.pk).exists() for employee in (source_employee, target_employee)):
        raise ValidationError('Оба сотрудника должны быть привязаны к этому филиалу.')
    source = SubdivisionDirectorCoeff.objects.filter(version=version, subdivision=subdivision, employee=source_employee)
    return copy_rows(source, SubdivisionDirectorCoeff, version, subdivision=subdivision, employee=target_employee)
