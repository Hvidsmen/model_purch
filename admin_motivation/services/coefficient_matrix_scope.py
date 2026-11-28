"""The version's global product matrix is authoritative for every local rate."""
from contextlib import contextmanager
from contextvars import ContextVar
from django.core.exceptions import ValidationError
from django.db import transaction
from ..models import (Goods, GlobalCoeff, GlobalDirectorCoeff, GlobalCoeffVersion,
                      SubdivisionCoeff, SubdivisionDirectorCoeff, CuratorCoefficient, CoefficientEditLog)

LOCAL_MODELS=(SubdivisionCoeff, SubdivisionDirectorCoeff, CuratorCoefficient)


_pending=ContextVar('coefficient_matrix_replacement',default=None)


@contextmanager
def replacing_globals():
    """Check the final matrix after an atomic replacement, not its empty midpoint."""
    if _pending.get() is not None:
        yield
        return
    pending=set();token=_pending.set(pending)
    try:
        yield
    except BaseException:
        _pending.reset(token)
        raise
    else:
        _pending.reset(token)
        for version_id in sorted(pending):clean_draft(version_id)


def goods_ids(version):
    return set(GlobalCoeff.objects.filter(version=version).values_list('goods_id',flat=True)) | set(GlobalDirectorCoeff.objects.filter(version=version).values_list('goods_id',flat=True))


def goods(version):
    return Goods.objects.filter(pk__in=goods_ids(version)).order_by('planning_group_sales','group','brand','pk')


def validate_rows(model, rows):
    if model not in LOCAL_MODELS:return
    scopes={}
    for row in rows:scopes.setdefault(row.version_id,set()).add(row.goods_id)
    for version,selected in scopes.items():
        extra=selected-goods_ids(version)
        if extra:
            labels=', '.join(str(g) for g in Goods.objects.filter(pk__in=extra).order_by('pk')[:5])
            raise ValidationError('Товара нет в глобальной матрице выбранной версии: '+labels+'. Сначала добавьте его глобально.')


@transaction.atomic
def clean_draft(version_id):
    pending=_pending.get()
    if pending is not None:
        pending.add(version_id)
        return 0
    version=GlobalCoeffVersion.objects.select_for_update().get(pk=version_id)
    latest=GlobalCoeffVersion.objects.exclude(status='superseded').order_by('-pk').first()
    if version.status!='draft' or not latest or latest.pk!=version.pk:return 0
    allowed=goods_ids(version);changes=[];before=version.revision
    for model in LOCAL_MODELS:
        rows=model.objects.filter(version=version).exclude(goods_id__in=allowed)
        for row in rows.values():
            changes.append(dict(model=model.__name__,pk=row['id'],goods_id=row['goods_id'],field='delete',
                before={k:str(v) if v is not None else None for k,v in row.items()},after=None))
        rows.delete()
    if changes:
        version.refresh_from_db()
        CoefficientEditLog.objects.create(version=version,actor_label='Система',scope_label='Синхронизация с глобальной товарной матрицей: все подразделения и виды коэффициентов',
            revision_before=before,revision_after=version.revision,changed_count=len(changes),changes=changes)
    return len(changes)
