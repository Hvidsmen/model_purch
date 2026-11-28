"""Remove local-only products from the active draft, retaining an audit snapshot."""
from django.db import migrations


def clean(apps,schema_editor):
    Version=apps.get_model('admin_motivation','GlobalCoeffVersion')
    alias=schema_editor.connection.alias
    version=Version.objects.using(alias).exclude(status='superseded').order_by('-pk').first()
    if not version or version.status!='draft':return
    allowed=set()
    for name in ('GlobalCoeff','GlobalDirectorCoeff'):
        allowed.update(apps.get_model('admin_motivation',name).objects.using(alias).filter(version_id=version.pk).values_list('goods_id',flat=True))
    changes=[]
    for name in ('SubdivisionCoeff','SubdivisionDirectorCoeff','CuratorCoefficient'):
        rows=apps.get_model('admin_motivation',name).objects.using(alias).filter(version_id=version.pk).exclude(goods_id__in=allowed)
        for row in rows.values():
            changes.append(dict(model=name,pk=row['id'],goods_id=row['goods_id'],field='delete',before={k:str(v) if v is not None else None for k,v in row.items()},after=None))
        rows.delete()
    if changes:
        Version.objects.using(alias).filter(pk=version.pk).update(revision=version.revision+1)
        apps.get_model('admin_motivation','CoefficientEditLog').objects.using(alias).create(version_id=version.pk,actor_label='Система',
            scope_label='Синхронизация с глобальной товарной матрицей: все подразделения и виды коэффициентов',revision_before=version.revision,
            revision_after=version.revision+1,changed_count=len(changes),changes=changes)


class Migration(migrations.Migration):
    dependencies=[('admin_motivation','0057_faopaymentclosure')]
    operations=[migrations.RunPython(clean,migrations.RunPython.noop)]
