"""Narrow, trial-only recovery of fixture precision and omitted reference links."""
from datetime import datetime,timezone
from itertools import islice
from django.apps import apps
from django.core.exceptions import ValidationError
from django.db import models,transaction
from .trial_transfer import require_trial,canonical,EXCLUDED


def same_millisecond(source,target):
    if not isinstance(source,datetime) or not isinstance(target,datetime):return False
    def utc(value):return value.astimezone(timezone.utc) if value.tzinfo else value
    source,target=utc(source),utc(target)
    return source.replace(microsecond=source.microsecond//1000*1000)==target


def restore_dates(model,source_rows):
    fields=[field.attname for field in model._meta.concrete_fields if isinstance(field,models.DateTimeField)]
    pk=model._meta.pk.attname
    count=0;source_rows=iter(source_rows)
    while batch:=list(islice(source_rows,500)):
        targets={row[pk]:row for row in model._base_manager.using('default').filter(pk__in=[row[pk] for row in batch]).values(pk,*fields)}
        for row in batch:
            target=targets.get(row[pk])
            if target is None:raise ValidationError('В SQL отсутствует строка '+model._meta.label)
            changed={}
            for field in fields:
                if canonical(row[field])==canonical(target[field]):continue
                if not same_millisecond(row[field],target[field]):
                    raise ValidationError('Различие даты не является потерей микросекунд: '+model._meta.label+'.'+field)
                changed[field]=row[field]
            if changed:
                model._base_manager.using('default').filter(pk=row[pk]).update(**changed)
                count+=1
    return count


def restore_references(model,source_rows):
    """Preserve original PKs; conflicting rows are never overwritten."""
    count=0;keys=set()
    pk=model._meta.pk.attname
    for row in source_rows:
        keys.add(row[pk])
        target=model._base_manager.using('default').filter(pk=row[pk]).values(*row).first()
        if target is not None:
            if canonical(target)!=canonical(row):raise ValidationError('Конфликт справочника '+model._meta.label)
            continue
        model(**row).save_base(raw=True,force_insert=True,using='default');count+=1
    if model._base_manager.using('default').exclude(pk__in=keys).exists():raise ValidationError('Лишние строки справочника '+model._meta.label)
    return count


def restore_links(model,source_pairs):
    fields=[field.attname for field in model._meta.concrete_fields if field.is_relation]
    source=set(source_pairs)
    target=set(model._base_manager.using('default').values_list(*fields))
    if target-source:raise ValidationError('Лишние связи в SQL: '+model._meta.label)
    for pair in source-target:model(**dict(zip(fields,pair))).save_base(raw=True,force_insert=True,using='default')
    return len(source-target)


def repair_snapshot():
    connection=require_trial()
    with connection.cursor() as cursor:
        cursor.execute("SELECT CAST(value AS nvarchar(100)) FROM sys.extended_properties WHERE class=0 AND name=N'PortalSqliteTrialPhase'")
        phase=cursor.fetchone()
    if not phase or phase[0]!='loading':raise ValidationError('Исправление разрешено только до успешной сверки тестовой базы.')
    report={'datetime_rows':{},'reference_rows':{},'links':{}}
    with transaction.atomic(using='default'):
        for model in apps.get_models():
            if not model._meta.managed or model._meta.proxy or model._meta.swapped or model._meta.label_lower in EXCLUDED:continue
            dates=[field.attname for field in model._meta.concrete_fields if isinstance(field,models.DateTimeField)]
            if dates:
                rows=model._base_manager.using('trial_source').values(model._meta.pk.attname,*dates).iterator(chunk_size=500)
                count=restore_dates(model,rows)
                if count:report['datetime_rows'][model._meta.label_lower]=count
        for label in ('contenttypes.ContentType','auth.Permission'):
            model=apps.get_model(label)
            count=restore_references(model,model._base_manager.using('trial_source').values().iterator(chunk_size=500))
            if count:report['reference_rows'][label]=count
        curator=apps.get_model('admin_motivation','CuratorEmployee')
        group=apps.get_model('auth','Group')
        for parent,name in ((curator,'subdivisions'),(curator,'included_excluded_2027'),(group,'permissions')):
            model=parent._meta.get_field(name).remote_field.through
            fields=[field.attname for field in model._meta.concrete_fields if field.is_relation]
            count=restore_links(model,model._base_manager.using('trial_source').values_list(*fields).iterator(chunk_size=500))
            if count:report['links'][model._meta.label_lower]=count
        connection.check_constraints()
    return report
