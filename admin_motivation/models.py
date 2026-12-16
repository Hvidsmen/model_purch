import pandas as pd
from uuid import uuid4
from decimal import Decimal
from django.db import models, transaction
from django.utils.translation.template import dot_re
from sqlalchemy import ForeignKey

from .conns import *


# Create your models here.


class Chanel(models.Model):
    id = models.AutoField(primary_key=True)
    chanel_name = models.CharField(max_length=255, unique=True)

    def __str__(self):
        return self.chanel_name


class MotivationDimensionExclusion(models.Model):
    COEFFICIENT_TYPES = (('Политики', 'Политики'), ('Продажи', 'Продажи'), ('Директора', 'Директора'))
    coefficient_type = models.CharField('Вид коэффициентов', max_length=30, choices=COEFFICIENT_TYPES)
    value = models.CharField('Значение', max_length=255)
    enabled = models.BooleanField('Исключать', default=True)
    comment = models.CharField('Комментарий', max_length=500, blank=True)
    dimension = None

    class Meta:
        abstract = True
        ordering = ('coefficient_type', 'value')
        unique_together = (('coefficient_type', 'value'),)

    def clean(self):
        from django.core.exceptions import ValidationError
        from .services.motivation_exclusions import normalize
        self.value = normalize(self.value, self.dimension)
        if not self.value:
            raise ValidationError({'value': 'Укажите значение исключения.'})
        values = type(self).objects.exclude(pk=self.pk).filter(coefficient_type=self.coefficient_type).values_list('value', flat=True)
        if any(normalize(v, self.dimension)==self.value for v in values):
            raise ValidationError({'value': 'Такое исключение для этого вида коэффициентов уже есть.'})

    def __str__(self):return self.coefficient_type + ': ' + self.value


class MotivationPlanningGroupExclusion(MotivationDimensionExclusion):
    dimension = 'group'
    class Meta(MotivationDimensionExclusion.Meta):
        abstract = False
        verbose_name = 'исключение группы планов продаж'
        verbose_name_plural = 'исключения групп планов продаж'


class MotivationChannelExclusion(MotivationDimensionExclusion):
    dimension = 'channel'
    class Meta(MotivationDimensionExclusion.Meta):
        abstract = False
        verbose_name = 'исключение канала'
        verbose_name_plural = 'исключения каналов'


class MotivationSubdivisionExclusion(models.Model):
    subdivision_name = models.CharField('SubdivisionName', max_length=255, unique=True)
    enabled = models.BooleanField('Исключать из мотивации', default=True)
    comment = models.CharField('Комментарий', max_length=500, blank=True)

    class Meta:
        ordering = ('subdivision_name',)
        verbose_name = 'исключение подразделения из мотивации'
        verbose_name_plural = 'исключения подразделений из мотивации'

    def clean(self):
        from django.core.exceptions import ValidationError
        self.subdivision_name = self.subdivision_name.strip()
        if not self.subdivision_name:
            raise ValidationError({'subdivision_name': 'Укажите SubdivisionName.'})
        if type(self).objects.exclude(pk=self.pk).filter(subdivision_name__iexact=self.subdivision_name).exists():
            raise ValidationError({'subdivision_name': 'Такое имя уже есть в справочнике.'})

    def __str__(self):
        return self.subdivision_name


class ActiveSubdivisionManager(models.Manager):
    def get_queryset(self):
        from .services.subdivision_name_lookup import ExcludedSubdivisionName
        from .services.subdivision_scope import excluded_names
        queryset = super().get_queryset().filter(merged_into__isnull=True)
        names = excluded_names()
        if names:
            queryset = queryset.exclude(ExcludedSubdivisionName(models.F('subdivision_name'), names))
        return queryset


class Subdivision(models.Model):
    objects = ActiveSubdivisionManager()
    all_objects = models.Manager()
    merged_into = models.ForeignKey('self', null=True, blank=True, on_delete=models.PROTECT, related_name='merged_sources')
    merge_policy = models.CharField(max_length=10, default='target')
    merged_at = models.DateTimeField(null=True, blank=True)

    id = models.AutoField(primary_key=True)
    subdivision_key = models.CharField(max_length=255, unique=True)
    subdivision_name = models.CharField(max_length=255)
    subdivision_global = models.CharField(max_length=255)
    chanel = models.ForeignKey(Chanel, on_delete=models.CASCADE)

    def __str__(self):
        return self.subdivision_key

    @classmethod
    def get_or_create(cls):
        engine = create_engine('vm-dwh', 'DataWH')
        df = pd.read_sql("""
                    SELECT DISTINCT
                        SubdivisionName
                        ,SubdivisionName
                        ,SubdivisionName
                        ,Chanel
                    from 
                        DataWH.dbo.Subdivisions
                    WHERE
                        Chanel = 'Дилерский'

                    """, con=engine)
        from .services.subdivision_scope import included
        for i, row in df.iterrows():
            subdivision_key, subdivision_name, subdivision_global, chanel = row
            if not included(subdivision_name):continue
            chanel = Chanel.objects.get(chanel_name=chanel)
            if len(cls.all_objects.filter(subdivision_key=subdivision_key)) == 0:
                no = cls.objects.create(subdivision_key=subdivision_key,subdivision_name=subdivision_name,subdivision_global=subdivision_global,chanel=chanel)
                no.save()
            else:
                no = cls.all_objects.get(subdivision_key=subdivision_key)
                no.subdivision_name=subdivision_name
                no.subdivision_global=subdivision_global
                no.chanel=chanel
                no.save()
        return cls.objects.all()


class Goods(models.Model):
    id = models.AutoField(primary_key=True)
    goods_key = models.CharField(max_length=255, unique=True)
    planning_group_sales = models.CharField(max_length=255)
    group = models.CharField(max_length=255)
    brand = models.CharField(max_length=255)

    def __str__(self):
        return self.goods_key

    @classmethod
    def get_matrix_str(cls):

        pg_sales = Goods.objects.values_list('planning_group_sales').distinct()
        pg_dict = {}
        for pg in pg_sales:
            pg = pg[0]
            pg_dict[pg] = {}
            groups = Goods.objects.filter(planning_group_sales=pg).values_list('group').distinct()
            gp_dict = {}
            for gr in groups:
                gr = gr[0]
                goods = Goods.objects.filter(planning_group_sales=pg, group=gr)
                gp_dict[gr] = goods
            pg_dict[pg] = gp_dict
        return pg_dict


class TypeCoeff(models.Model):
    id = models.AutoField(primary_key=True)
    type_coeff_name = models.CharField(max_length=255)

    def __str__(self):
        return self.type_coeff_name


class SegmentCoeff(models.Model):
    id = models.AutoField(primary_key=True)
    segment_name = models.CharField(max_length=255)

    def __str__(self):
        return self.segment_name


class VariationCalculate(models.Model):
    id = models.AutoField(primary_key=True)
    variation_name = models.CharField(max_length=255, unique=True)

    def __str__(self):
        return self.variation_name


class VersionQuerySet(models.QuerySet):
    def update(self, **kwargs):
        from django.core.exceptions import ValidationError
        if set(kwargs) - {'revision'}:
            raise ValidationError('Изменение версии выполняется через создание или утверждение с сохранением истории.')
        return super().update(**kwargs)

    def bulk_create(self, *args, **kwargs):
        from django.core.exceptions import ValidationError
        raise ValidationError('Создавайте версии через сервис создания черновика.')

    def delete(self):
        from django.core.exceptions import ValidationError
        raise ValidationError('История версий не удаляется.')


class GlobalCoeffVersion(models.Model):
    class Status(models.TextChoices):
        DRAFT = 'draft', 'Черновик'
        FINANCE_REVIEW = 'finance_review', 'На проверке у финансиста'
        DIRECTOR_REVIEW = 'director_review', 'На утверждении у генерального директора'
        APPROVED = 'approved', 'Утверждена'
        SUPERSEDED = 'superseded', 'Заменена'

    objects = VersionQuerySet.as_manager()
    effective_from = models.DateField('Дата начала действия')
    title = models.CharField('Название', max_length=255, blank=True)
    created_at = models.DateTimeField('Создана', auto_now_add=True)
    status = models.CharField('Статус', max_length=16, choices=Status.choices, default=Status.DRAFT)
    approved_at = models.DateTimeField('Утверждена', null=True, blank=True)
    replaced_by = models.ForeignKey('self', on_delete=models.PROTECT, null=True, blank=True, related_name='replaced_versions')
    revision = models.PositiveBigIntegerField(default=0)
    payout_threshold = models.DecimalField('Порог выполнения плана для выплаты',max_digits=9,decimal_places=8,default='0.8')
    planning_rules = models.JSONField('Правила групп планов продаж',default=list,blank=True)
    individual_rules = models.JSONField('Индивидуальные правила мотивации',default=list,blank=True)
    fallback_variation = models.CharField('Формула при отсутствии точной настройки', max_length=64, blank=True, default='', choices=[('', 'Прежнее правило по группе товара'), ('Группа планов продаж', 'Группа планов продаж'), ('Подразделение', 'Подразделение'), ('Подразделение(Глобально)', 'Подразделение(Глобально)')])

    class Meta:
        ordering = ['effective_from', 'pk']
        verbose_name = 'Версия коэффициентов мотивации'
        verbose_name_plural = 'Версии коэффициентов мотивации'
        constraints = [models.UniqueConstraint(fields=['effective_from'], condition=models.Q(status='approved'), name='unique_approved_motivation_start')]

    def __str__(self):
        return f'{self.title or "Версия"} с {self.effective_from:%d.%m.%Y}'

    @property
    def fallback_choices(self):
        return self._meta.get_field('fallback_variation').choices

    @property
    def payout_threshold_percent(self):
        return self.payout_threshold * 100

    @property
    def approval(self):
        """Latest immutable approval; reopened versions may be approved repeatedly."""
        return self.approvals.order_by('-pk').first()

    @property
    def is_editable(self):
        latest = type(self).objects.exclude(status=self.Status.SUPERSEDED).order_by('-pk').first()
        return self.status == self.Status.DRAFT and latest is not None and latest.pk == self.pk

    def clean(self):
        from datetime import date
        from django.core.exceptions import ValidationError
        super().clean()
        if self.payout_threshold is None or not self.payout_threshold.is_finite() or not 0<=self.payout_threshold<=1:
            raise ValidationError({'payout_threshold':'Порог должен быть от 0 до 1.'})
        if self.effective_from is None or self.effective_from < date(2001, 1, 1):
            raise ValidationError({'effective_from': 'Дата версии не может быть раньше 01.01.2001.'})
        from .services.planning_group_rules import validate
        validate(self.planning_rules)
        from .services.individual_rules import validate as validate_individual
        validate_individual(self.individual_rules)
        if self.pk:
            original = type(self).objects.get(pk=self.pk)
            if original.payout_threshold != self.payout_threshold and not self.is_editable:
                raise ValidationError('Порог выплаты можно изменять только в последнем черновике.')
            if original.individual_rules != self.individual_rules and not self.is_editable:
                raise ValidationError('Индивидуальные правила можно изменять только в последнем черновике.')
            if original.planning_rules != self.planning_rules and not self.is_editable:
                raise ValidationError('Правила групп можно изменять только в последнем черновике.')
            self.revision = original.revision
            if original.fallback_variation != self.fallback_variation and not self.is_editable:
                raise ValidationError('Формулу по умолчанию можно изменять только в последнем черновике.')
            if original.effective_from != self.effective_from:
                raise ValidationError({'effective_from': 'Дата сохранённой версии не изменяется. Создайте копию с другой датой.'})
            if any(getattr(original, name) != getattr(self, name) for name in ['status', 'approved_at', 'replaced_by_id']):
                raise ValidationError('Для изменения статуса используйте утверждение версии.')
            if original.status != self.Status.DRAFT and original.title != self.title:
                raise ValidationError('Утверждённая или заменённая версия доступна только для просмотра.')
        else:
            if self.status != self.Status.DRAFT:
                raise ValidationError('Новая версия создаётся как черновик.')
            latest = type(self).objects.exclude(status=self.Status.SUPERSEDED).order_by('-pk').first()
            if not latest and self.effective_from != date(2001, 1, 1):
                raise ValidationError({'effective_from': 'Первая версия должна начинаться с 01.01.2001.'})
            if latest and self.effective_from <= latest.effective_from and not getattr(self, '_allow_overwrite', False):
                raise ValidationError({'effective_from': 'Новая версия должна начинаться позже последней версии либо подтвердите возможность замены.'})

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        from django.core.exceptions import ValidationError
        raise ValidationError('История версий не удаляется.')


def touch_version(version_id):
    GlobalCoeffVersion.objects.filter(pk=version_id).update(revision=models.F('revision') + 1)


class GlobalCoeffQuerySet(models.QuerySet):
    def check_editable(self):
        from django.core.exceptions import ValidationError
        latest = GlobalCoeffVersion.objects.select_for_update().exclude(status='superseded').order_by('-pk').first()
        if self.exists() and (not latest or latest.status != 'draft' or self.exclude(version=latest).exists()):
            raise ValidationError('Историческая версия доступна только для просмотра.')

    @transaction.atomic
    def update(self, **kwargs):
        from django.core.exceptions import ValidationError
        self.check_editable()
        if 'version' in kwargs or 'version_id' in kwargs:
            raise ValidationError('Нельзя переносить коэффициенты между версиями.')
        version_ids = list(self.values_list('version_id', flat=True).distinct())
        if self.model.__name__ in ('SubdivisionCoeff','SubdivisionDirectorCoeff','CuratorCoefficient') and any(k in kwargs for k in ('goods','goods_id')):
            from .services.coefficient_matrix_scope import validate_rows
            good=kwargs.get('goods_id',getattr(kwargs.get('goods'),'pk',None))
            validate_rows(self.model,[self.model(version_id=v,goods_id=good) for v in version_ids])
        result = super().update(**kwargs)
        for version_id in version_ids:
            touch_version(version_id)
        return result

    @transaction.atomic
    def delete(self):
        self.check_editable()
        version_ids = list(self.values_list('version_id', flat=True).distinct())
        result = super().delete()
        for version_id in version_ids:
            touch_version(version_id)
            if self.model.__name__ in ('GlobalCoeff','GlobalDirectorCoeff'):
                from .services.coefficient_matrix_scope import clean_draft
                clean_draft(version_id)
        return result

    @transaction.atomic
    def bulk_create(self, objs, *args, **kwargs):
        from django.core.exceptions import ValidationError
        objs = list(objs)
        latest = GlobalCoeffVersion.objects.select_for_update().exclude(status='superseded').order_by('-pk').first()
        if any(not latest or latest.status != 'draft' or obj.version_id != latest.pk for obj in objs):
            raise ValidationError('Нельзя добавлять строки в историческую версию.')
        from .services.coefficient_matrix_scope import validate_rows
        validate_rows(self.model,objs)
        result = super().bulk_create(objs, *args, **kwargs)
        if objs:
            touch_version(latest.pk)
        return result


class GlobalCoeff(models.Model):
    objects = GlobalCoeffQuerySet.as_manager()
    id = models.AutoField(primary_key=True)
    version = models.ForeignKey(GlobalCoeffVersion, on_delete=models.PROTECT, related_name='coefficients')
    goods = models.ForeignKey(Goods, on_delete=models.PROTECT)
    type_coeff = models.ForeignKey(TypeCoeff, on_delete=models.PROTECT)
    segment = models.ForeignKey(SegmentCoeff, on_delete=models.PROTECT)
    motivation_coeff = models.FloatField()
    manager_coeff = models.FloatField()
    variation_calculate = models.ForeignKey(VariationCalculate, on_delete=models.PROTECT)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['version', 'goods', 'type_coeff', 'segment'],
                                               name='unique_global_coeff_version_cell')]

    def __str__(self):
        return f'{self.version}: {self.goods} - {self.segment} = {self.type_coeff}'

    def check_editable(self):
        from django.core.exceptions import ValidationError
        latest = GlobalCoeffVersion.objects.select_for_update().exclude(status='superseded').order_by('-pk').first()
        if not latest or latest.status != 'draft' or self.version_id != latest.pk:
            raise ValidationError('Историческая версия доступна только для просмотра.')
        if self.pk and type(self).objects.get(pk=self.pk).version_id != self.version_id:
            raise ValidationError('Нельзя переносить коэффициент между версиями.')

    @transaction.atomic
    def save(self, *args, **kwargs):
        self.check_editable()
        result = super().save(*args, **kwargs)
        touch_version(self.version_id)
        return result

    @transaction.atomic
    def delete(self, *args, **kwargs):
        self.check_editable()
        result = super().delete(*args, **kwargs)
        touch_version(self.version_id)
        if type(self).__name__ in ('GlobalCoeff','GlobalDirectorCoeff'):
            from .services.coefficient_matrix_scope import clean_draft
            clean_draft(self.version_id)
        return result

    @classmethod
    def get_matrix_str(cls, version, subdivision=None):
        queryset = cls.objects.filter(version=version)
        if subdivision is not None:
            queryset = queryset.filter(subdivision=subdivision)
        rows = list(queryset.select_related('goods', 'type_coeff', 'segment', 'variation_calculate'))
        types = list(TypeCoeff.objects.order_by('pk'))
        segments = list(SegmentCoeff.objects.order_by('pk'))
        cells = {(row.goods_id, row.type_coeff_id, row.segment_id): row for row in rows}
        goods = sorted({row.goods for row in rows}, key=lambda g: (g.planning_group_sales, g.group, g.brand, g.pk))
        matrix = {}
        for good in goods:
            matrix.setdefault(good.planning_group_sales, {}).setdefault(good.group, {})[good] = [
                [cells.get((good.pk, kind.pk, segment.pk)) for segment in segments] for kind in types]
        return matrix


class SubdivisionCoeff(models.Model):
    objects = GlobalCoeffQuerySet.as_manager()
    id = models.AutoField(primary_key=True)
    version = models.ForeignKey(GlobalCoeffVersion, on_delete=models.PROTECT, related_name='subdivision_coefficients')
    subdivision = models.ForeignKey(Subdivision, on_delete=models.PROTECT)
    goods = models.ForeignKey(Goods, on_delete=models.PROTECT)
    type_coeff = models.ForeignKey(TypeCoeff, on_delete=models.PROTECT)
    segment = models.ForeignKey(SegmentCoeff, on_delete=models.PROTECT)
    motivation_coeff = models.FloatField()
    manager_coeff = models.FloatField()
    variation_calculate = models.ForeignKey(VariationCalculate, on_delete=models.PROTECT)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['version', 'subdivision', 'goods', 'type_coeff', 'segment'],
                                               name='unique_sub_coeff_version_cell')]

    check_editable = GlobalCoeff.check_editable
    @transaction.atomic
    def save(self, *args, **kwargs):
        self.check_editable()
        from .services.coefficient_matrix_scope import validate_rows
        validate_rows(type(self),[self])
        result = super().save(*args, **kwargs)
        touch_version(self.version_id)
        return result

    @transaction.atomic
    def delete(self, *args, **kwargs):
        self.check_editable()
        result = super().delete(*args, **kwargs)
        touch_version(self.version_id)
        return result

    @classmethod
    def get_matrix_str(cls, subdivision, version):
        return GlobalCoeff.get_matrix_str.__func__(cls, version, subdivision)


class PlanningGroupSales(models.Model):
    id = models.AutoField(primary_key=True)
    name = models.CharField(max_length=255, unique=True)

    def __str__(self):
        return self.name

    @classmethod
    def create_from_dwh(cls):
        engine = create_engine('vm-dwh', 'DataWH')
        df = pd.read_sql("""
        SELECT DISTINCT
            PlanningGroupSalesErp
        FROM 
            DataWH.dbo.ModelCodeERP
        where 
            PlanningGroupSalesErp != ''
        """, con=engine)
        for i, row in df.iterrows():
            name = row[0]
            if len(cls.objects.filter(name=name)) == 0:
                no = cls.objects.create(name=name)
                no.save()
        return cls.objects.all()


class GroupGoods(models.Model):
    id = models.AutoField(primary_key=True)
    name = models.CharField(max_length=255, unique=True)

    def __str__(self):
        return self.name

    @classmethod
    def create_from_dwh(cls):
        engine = create_engine('vm-dwh', 'DataWH')
        df = pd.read_sql("""
            SELECT DISTINCT
                GroupERP
            FROM 
                DataWH.dbo.ModelCodeERP
            where 
                GroupERP != ''
            """, con=engine)
        for i, row in df.iterrows():
            name = row[0]
            if len(cls.objects.filter(name=name)) == 0:
                no = cls.objects.create(name=name)
                no.save()
        return cls.objects.all()


class Brand(models.Model):
    id = models.AutoField(primary_key=True)
    name = models.CharField(max_length=255, unique=True)

    def __str__(self):
        return self.name

    @classmethod
    def create_from_dwh(cls):
        engine = create_engine('vm-dwh', 'DataWH')
        df = pd.read_sql("""
                SELECT DISTINCT
                    BrandName
                FROM 
                    DataWH.dbo.ModelCodeERP
                where 
                    BrandName != ''
                """, con=engine)
        for i, row in df.iterrows():
            name = row[0]
            if len(cls.objects.filter(name=name)) == 0:
                no = cls.objects.create(name=name)
                no.save()

        return cls.objects.all()


class YearMotivation(models.Model):
    id = models.AutoField(primary_key=True)
    year = models.IntegerField()


class QuarterApplyCoeff(models.Model):
    id = models.AutoField(primary_key=True)
    quarter = models.IntegerField()


class KindManagerCoeff(models.Model):
    id = models.AutoField(primary_key=True)
    name = models.CharField(max_length=255)


class SubdivisionManagerCoeff(models.Model):
    objects = GlobalCoeffQuerySet.as_manager()
    id = models.AutoField(primary_key=True)
    version = models.ForeignKey(GlobalCoeffVersion, on_delete=models.PROTECT, related_name='manager_coefficients')
    subdivision = models.ForeignKey(Subdivision, on_delete=models.PROTECT)
    coeff = models.FloatField()
    kind = models.ForeignKey(KindManagerCoeff, on_delete=models.PROTECT, null=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['version', 'subdivision', 'kind'], name='unique_manager_coeff_version_kind')]

    check_editable = GlobalCoeff.check_editable

    @transaction.atomic
    def save(self, *args, **kwargs):
        self.check_editable()
        result = super().save(*args, **kwargs)
        touch_version(self.version_id)
        return result

    @transaction.atomic
    def delete(self, *args, **kwargs):
        self.check_editable()
        result = super().delete(*args, **kwargs)
        touch_version(self.version_id)
        return result


class ExampleFiles(models.Model):
    id = models.AutoField(primary_key=True)
    name = models.CharField(max_length=255)
    file = models.FileField(null=True, upload_to='excel')

class SalesPlanScenario(models.Model):
    is_deleted = models.BooleanField('Удалён из рабочих списков', default=False)
    title = models.CharField('Название сценария', max_length=255)
    source_version = models.CharField('Версия плана в MS SQL', max_length=255)
    source_type = models.CharField('Источник плана', max_length=16, default='planning', choices=[('planning','DataWH.planning.PlanSales'),('erp','DataWH.erp.РегистрыНакопления.ПланыПродаж')])
    created_at = models.DateTimeField(auto_now_add=True)
    loaded_at = models.DateTimeField(null=True, blank=True)
    calculated_at = models.DateTimeField(null=True, blank=True)
    summary_signature = models.CharField(max_length=64, blank=True, default='', editable=False)

    class Meta:
        ordering = ['-pk']

    def __str__(self):
        return self.title


class SalesPlanLineQuerySet(models.QuerySet):
    INPUT_FIELDS = {'source_subdivisions', 'scenario', 'scenario_id', 'plan_date', 'subdivision', 'planning_group_sales',
                    'group', 'brand', 'amount_usd', 'amount_ddp_usd', 'segment_amounts'}

    def invalidate_summary(self, extra_ids=()):
        # Lock the same parent row as the aggregate builder BEFORE changing inputs.
        ids = set(self.order_by().values_list('scenario_id', flat=True).distinct()) | set(extra_ids)
        SalesPlanScenario.objects.filter(pk__in=ids).update(summary_signature='')

    @transaction.atomic
    def update(self, **kwargs):
        if self.INPUT_FIELDS.intersection(kwargs):
            extra_ids = ()
            if 'scenario_id' in kwargs or 'scenario' in kwargs:
                target = kwargs.get('scenario_id', kwargs.get('scenario'))
                if isinstance(target, SalesPlanScenario):
                    target = target.pk
                extra_ids = [target] if isinstance(target, int) else SalesPlanScenario.objects.values_list('pk', flat=True)
            self.invalidate_summary(extra_ids)
        return super().update(**kwargs)

    @transaction.atomic
    def bulk_create(self, objs, *args, **kwargs):
        objs = list(objs)
        SalesPlanScenario.objects.filter(pk__in={obj.scenario_id for obj in objs}).update(summary_signature='')
        return super().bulk_create(objs, *args, **kwargs)

    @transaction.atomic
    def bulk_update(self, objs, fields, *args, **kwargs):
        objs = list(objs)
        if self.INPUT_FIELDS.intersection(fields):
            for offset in range(0, len(objs), 1000):
                batch = objs[offset:offset + 1000]
                self.filter(pk__in=[obj.pk for obj in batch]).invalidate_summary(obj.scenario_id for obj in batch)
        return super().bulk_update(objs, fields, *args, **kwargs)

    @transaction.atomic
    def delete(self):
        self.invalidate_summary()
        return super().delete()


class SalesPlanLine(models.Model):
    objects = SalesPlanLineQuerySet.as_manager()

    @transaction.atomic
    def save(self, *args, **kwargs):
        fields = kwargs.get('update_fields')
        if fields is None or SalesPlanLineQuerySet.INPUT_FIELDS.intersection(fields):
            ids = {self.scenario_id}
            if self.pk:
                ids.update(type(self).objects.filter(pk=self.pk).values_list('scenario_id', flat=True))
            SalesPlanScenario.objects.filter(pk__in=ids).update(summary_signature='')
        return super().save(*args, **kwargs)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        ids = set(type(self).objects.filter(pk=self.pk).values_list('scenario_id', flat=True)) | {self.scenario_id}
        SalesPlanScenario.objects.filter(pk__in=ids).update(summary_signature='')
        return super().delete(*args, **kwargs)

    scenario = models.ForeignKey(SalesPlanScenario, on_delete=models.CASCADE, related_name='lines')
    plan_date = models.DateField('Дата плана')
    subdivision = models.CharField(max_length=255)
    planning_group_sales = models.CharField(max_length=255)
    group = models.CharField(max_length=255)
    brand = models.CharField(max_length=255)
    amount_usd = models.DecimalField(max_digits=24, decimal_places=6)
    amount_ddp_usd = models.DecimalField('DDP, USD', max_digits=24, decimal_places=6, null=True, blank=True)
    segment_amounts = models.JSONField(default=dict)
    source_subdivisions = models.JSONField(default=dict, blank=True)
    coefficient_version = models.ForeignKey(GlobalCoeffVersion, on_delete=models.PROTECT, null=True, blank=True)
    calculation = models.JSONField(default=dict)
    policies_usd = models.DecimalField(max_digits=24, decimal_places=6, null=True)
    sales_usd = models.DecimalField(max_digits=24, decimal_places=6, null=True)
    directors_usd = models.DecimalField(max_digits=24, decimal_places=6, null=True, blank=True)
    curators_usd = models.DecimalField(max_digits=24, decimal_places=6, null=True, blank=True)
    total_usd = models.DecimalField(max_digits=24, decimal_places=6, null=True)

    class Meta:
        ordering = ['plan_date', 'subdivision', 'planning_group_sales', 'group', 'brand']
        indexes = [models.Index(fields=['scenario','subdivision'], name='mot_plan_scenario_sub_idx')]
        constraints = [models.UniqueConstraint(fields=['scenario', 'plan_date', 'subdivision', 'planning_group_sales', 'group', 'brand'], name='unique_motivation_sales_plan_line')]


class SalesPlanSummaryGroup(models.Model):
    scenario = models.ForeignKey(SalesPlanScenario, on_delete=models.CASCADE, related_name='summary_groups')
    # A materialized input scope, not a saved motivation calculation.
    version_key = models.BigIntegerField(null=True)
    subdivision = models.CharField(max_length=255)
    planning_group_sales = models.CharField(max_length=255)
    group = models.CharField(max_length=255)
    brand = models.CharField(max_length=255)
    # Decimal strings avoid SQLite SUM/REAL rounding and preserve large exact totals.
    amounts = models.JSONField()


class ApprovalQuerySet(models.QuerySet):
    def update(self, **kwargs):
        from django.core.exceptions import ValidationError
        raise ValidationError('История утверждений доступна только для просмотра.')

    def delete(self):
        from django.core.exceptions import ValidationError
        raise ValidationError('История утверждений не удаляется.')


class MotivationApproval(models.Model):
    objects = ApprovalQuerySet.as_manager()
    version = models.ForeignKey(GlobalCoeffVersion, on_delete=models.PROTECT, related_name='approvals')
    created_at = models.DateTimeField(auto_now_add=True)
    plan = models.ForeignKey(SalesPlanScenario, on_delete=models.PROTECT, null=True, blank=True)
    baseline = models.ForeignKey(GlobalCoeffVersion, on_delete=models.PROTECT, null=True, blank=True, related_name='baseline_approvals')
    replaced_ids = models.JSONField(default=list)
    summary = models.JSONField(default=dict)

    def save(self, *args, **kwargs):
        from django.core.exceptions import ValidationError
        if not self._state.adding:
            raise ValidationError('История утверждений доступна только для просмотра.')
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        from django.core.exceptions import ValidationError
        raise ValidationError('История утверждений не удаляется.')


def director_employee_code():
    return 'DIR-' + uuid4().hex


class CoefficientGroupCopyLog(models.Model):
    version = models.ForeignKey(GlobalCoeffVersion, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    actor = models.CharField(max_length=255)
    source_group = models.CharField(max_length=16)
    target_group = models.CharField(max_length=16)
    subdivision = models.ForeignKey(Subdivision, null=True, on_delete=models.PROTECT)
    employee_id_snapshot = models.PositiveBigIntegerField(null=True)
    changes = models.JSONField()


class DirectorEmployee(models.Model):
    is_archived = models.BooleanField('Удалён из справочника', default=False)
    full_name = models.CharField('ФИО сотрудника', max_length=255)
    position = models.CharField('Должность', max_length=255, blank=True)
    employee_code = models.CharField('Код сотрудника', max_length=64, unique=True, default=director_employee_code)
    subdivisions = models.ManyToManyField(Subdivision, related_name='directors', verbose_name='Филиалы')

    class Meta:
        ordering = ['full_name', 'employee_code']
        verbose_name = 'Директор'
        verbose_name_plural = 'Директора'

    def __str__(self):
        return f'{self.full_name} ({self.employee_code})'


class DirectorCoefficientBase(models.Model):
    variation_calculate = models.ForeignKey(VariationCalculate, null=True, blank=True, on_delete=models.PROTECT)
    objects = GlobalCoeffQuerySet.as_manager()
    version = models.ForeignKey(GlobalCoeffVersion, on_delete=models.PROTECT)
    goods = models.ForeignKey(Goods, on_delete=models.PROTECT)
    k0 = models.DecimalField('K0', max_digits=9, decimal_places=6, default=0)
    k1 = models.DecimalField('K1', max_digits=9, decimal_places=6, default=0)
    k2 = models.DecimalField('K2', max_digits=9, decimal_places=6, default=0)
    k3 = models.DecimalField('K3', max_digits=9, decimal_places=6, default=0)
    k4 = models.DecimalField('K4', max_digits=9, decimal_places=6, default=0)

    class Meta:
        abstract = True

    check_editable = GlobalCoeff.check_editable
    @transaction.atomic
    def save(self, *args, **kwargs):
        self.check_editable()
        from .services.coefficient_matrix_scope import validate_rows
        validate_rows(type(self),[self])
        result = super().save(*args, **kwargs)
        touch_version(self.version_id)
        return result

    @transaction.atomic
    def delete(self, *args, **kwargs):
        self.check_editable()
        result = super().delete(*args, **kwargs)
        touch_version(self.version_id)
        if type(self).__name__ in ('GlobalCoeff','GlobalDirectorCoeff'):
            from .services.coefficient_matrix_scope import clean_draft
            clean_draft(self.version_id)
        return result


class GlobalDirectorCoeff(DirectorCoefficientBase):
    class Meta:
        verbose_name = 'Глобальные коэффициенты директоров'
        verbose_name_plural = 'Глобальные коэффициенты директоров'
        constraints = [
            models.UniqueConstraint(fields=['version', 'goods'], name='unique_global_director_goods'),
            models.CheckConstraint(condition=models.Q(**{f'k{i}__gte': -1 for i in range(5)}, **{f'k{i}__lte': 1 for i in range(5)}), name='global_director_coeff_range'),
        ]


class SubdivisionDirectorCoeff(DirectorCoefficientBase):
    subdivision = models.ForeignKey(Subdivision, on_delete=models.PROTECT)
    employee = models.ForeignKey(DirectorEmployee, on_delete=models.PROTECT)

    class Meta:
        verbose_name = 'Коэффициенты директора филиала'
        verbose_name_plural = 'Коэффициенты директоров филиалов'
        constraints = [
            models.UniqueConstraint(fields=['version', 'subdivision', 'employee', 'goods'], name='unique_local_director_goods'),
            models.CheckConstraint(condition=models.Q(**{f'k{i}__gte': -1 for i in range(5)}, **{f'k{i}__lte': 1 for i in range(5)}), name='local_director_coeff_range'),
        ]


class MotivationCalculationSchedule(models.Model):
    variant = models.CharField('Вариант расчёта', max_length=20, default='main', choices=[('main', 'Основной · IV квартал'), ('all_2026', 'Все кварталы 2026'), ('test_2025', 'Пересчёт 2025')])
    payout_threshold = models.DecimalField('Порог выполнения плана для выплаты', max_digits=9, decimal_places=8, default=Decimal('0.8'))
    fact_year = models.PositiveSmallIntegerField('Год факта', null=True, blank=True)
    plan_version = models.CharField('Версия плана продаж в MS SQL', max_length=500, blank=True)
    quarter_share = models.DecimalField('Квартальная доля, %', max_digits=9, decimal_places=6, default=80)
    year_share = models.DecimalField('Годовая доля, %', max_digits=9, decimal_places=6, default=20)
    key = models.UUIDField(default=uuid4, unique=True, editable=False)
    name = models.CharField('Название задания', max_length=120)
    enabled = models.BooleanField('Расписание включено', default=False)
    mode = models.CharField('Расписание', max_length=10, choices=[('manual', 'Только вручную'), ('daily', 'Ежедневно'), ('once', 'Однократно')], default='manual')
    run_at = models.DateTimeField('Дата и время по Москве', null=True, blank=True)
    synced = models.BooleanField(default=False, editable=False)
    error = models.TextField(blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name


class SubdivisionMergeLog(models.Model):
    source = models.ForeignKey(Subdivision, on_delete=models.PROTECT, related_name='+')
    target = models.ForeignKey(Subdivision, on_delete=models.PROTECT, related_name='+')
    version = models.ForeignKey(GlobalCoeffVersion, on_delete=models.PROTECT)
    policy = models.CharField(max_length=10)
    details = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

class DiscountSegment(models.Model):
    """Discount percentage thresholds O0–O4 in a shared coefficient version."""
    objects = GlobalCoeffQuerySet.as_manager()
    version = models.ForeignKey(GlobalCoeffVersion, on_delete=models.PROTECT, related_name='discount_segments')
    type_discount = models.CharField('Тип скидки', max_length=255)
    o0 = models.DecimalField('O0', max_digits=9, decimal_places=4, null=True, blank=True)
    o1 = models.DecimalField('O1', max_digits=9, decimal_places=4, null=True, blank=True)
    o2 = models.DecimalField('O2', max_digits=9, decimal_places=4, null=True, blank=True)
    o3 = models.DecimalField('O3', max_digits=9, decimal_places=4, null=True, blank=True)
    o4 = models.DecimalField('O4', max_digits=9, decimal_places=4, null=True, blank=True)

    class Meta:
        ordering = ['type_discount', 'pk']
        constraints = [models.UniqueConstraint(fields=['version', 'type_discount'], name='unique_discount_type_version')]
        verbose_name = 'Сегменты скидки'
        verbose_name_plural = 'Сегменты скидок'

    def clean(self):
        from django.core.exceptions import ValidationError
        from decimal import Decimal, InvalidOperation
        self.type_discount = (self.type_discount or '').strip()
        if not self.type_discount:
            raise ValidationError({'type_discount': 'Укажите тип скидки.'})
        if type(self).objects.filter(version_id=self.version_id, type_discount__iexact=self.type_discount).exclude(pk=self.pk).exists():
            raise ValidationError({'type_discount': 'Такой тип скидки уже есть в версии.'})
        previous = None
        for field in ('o0', 'o1', 'o2', 'o3', 'o4'):
            value = getattr(self, field)
            if value is None:
                continue
            try:
                value = Decimal(value)
            except (InvalidOperation, TypeError, ValueError):
                raise ValidationError({field: 'Укажите число от 0 до 100.'})
            if not value.is_finite() or value < 0 or value > 100:
                raise ValidationError({field: 'Укажите процент от 0 до 100.'})
            if previous is not None and value < previous:
                raise ValidationError({field: 'Пороги O0–O4 должны идти по возрастанию.'})
            previous = value

    check_editable = GlobalCoeff.check_editable

    @transaction.atomic
    def save(self, *args, **kwargs):
        self.check_editable()
        self.full_clean()
        result = super().save(*args, **kwargs)
        touch_version(self.version_id)
        return result

    @transaction.atomic
    def delete(self, *args, **kwargs):
        self.check_editable()
        result = super().delete(*args, **kwargs)
        touch_version(self.version_id)
        return result

class VersionReopenLog(models.Model):
    version = models.ForeignKey(GlobalCoeffVersion, on_delete=models.PROTECT, related_name='reopen_history')
    actor = models.ForeignKey('auth.User', on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    reason = models.TextField()
    snapshot = models.JSONField()
    restored_version_ids = models.JSONField(default=list)


class ManagerCorrectionLog(models.Model):
    version = models.ForeignKey(GlobalCoeffVersion, on_delete=models.PROTECT, related_name='manager_correction_history')
    subdivision = models.ForeignKey(Subdivision, on_delete=models.PROTECT)
    actor = models.ForeignKey('auth.User', on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    reason = models.TextField()
    changes = models.JSONField()
    previous_revision = models.PositiveBigIntegerField()


class MotivationExportLog(models.Model):
    fingerprint = models.CharField(max_length=64)
    snapshot = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)


class MotivationExecution(models.Model):
    run_id = models.UUIDField(unique=True)
    job_key = models.UUIDField()
    state = models.CharField(max_length=20)
    started_at = models.DateTimeField()
    completed_at = models.DateTimeField(null=True)
    parameters = models.JSONField(default=dict)
    export_snapshot = models.JSONField(default=dict)
    observed_at = models.DateTimeField(auto_now=True)


class CoefficientBalanceLog(models.Model):
    version = models.ForeignKey(GlobalCoeffVersion, null=True, blank=True, on_delete=models.SET_NULL)
    plan = models.ForeignKey(SalesPlanScenario, on_delete=models.PROTECT)
    user = models.ForeignKey('auth.User', null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)
    parameters = models.JSONField(default=dict)
    result = models.JSONField(default=dict)
    fingerprint = models.CharField(max_length=64)


class MotivationReview(models.Model):
    """A submission is immutable; decisions are append-only events."""
    objects = ApprovalQuerySet.as_manager()
    version = models.ForeignKey(GlobalCoeffVersion, on_delete=models.PROTECT, related_name='reviews')
    plan = models.ForeignKey(SalesPlanScenario, on_delete=models.PROTECT)
    baseline = models.ForeignKey(GlobalCoeffVersion, on_delete=models.PROTECT, null=True, blank=True, related_name='baseline_reviews')
    submitted_by = models.ForeignKey('auth.User', on_delete=models.SET_NULL, null=True)
    actor_label = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True)
    fingerprint = models.CharField(max_length=64)
    snapshot = models.JSONField()
    changes = models.JSONField(default=list)
    summary = models.JSONField(default=dict)
    comment = models.TextField(blank=True)

    def save(self, *args, **kwargs):
        if not self._state.adding:
            from django.core.exceptions import ValidationError
            raise ValidationError('Отправленный набор сохраняется в истории без изменений.')
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        from django.core.exceptions import ValidationError
        raise ValidationError('История проверок не удаляется.')


class MotivationReviewEvent(models.Model):
    objects = ApprovalQuerySet.as_manager()
    review = models.ForeignKey(MotivationReview, on_delete=models.PROTECT, related_name='events')
    actor = models.ForeignKey('auth.User', on_delete=models.SET_NULL, null=True)
    actor_label = models.CharField(max_length=255)
    actor_role = models.CharField(max_length=64)
    action = models.CharField(max_length=20, choices=[('submitted', 'Отправлено финансисту'), ('agreed', 'Согласовано финансистом'), ('returned', 'Возвращено на доработку'), ('approved', 'Утверждено'), ('override', 'Утверждено администратором без проверок')])
    comment = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def save(self, *args, **kwargs):
        if not self._state.adding:
            from django.core.exceptions import ValidationError
            raise ValidationError('История решений не изменяется.')
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        from django.core.exceptions import ValidationError
        raise ValidationError('История решений не удаляется.')


class CoefficientEditLog(models.Model):
    """Verified draft table saves; deleting an unused draft also removes its edit journal."""
    version = models.ForeignKey(GlobalCoeffVersion, on_delete=models.CASCADE, related_name='edit_history')
    subdivision = models.ForeignKey(Subdivision, on_delete=models.SET_NULL, null=True, blank=True)
    employee = models.ForeignKey(DirectorEmployee, on_delete=models.SET_NULL, null=True, blank=True)
    actor = models.ForeignKey('auth.User', on_delete=models.SET_NULL, null=True)
    actor_label = models.CharField(max_length=255)
    scope_label = models.CharField(max_length=512)
    created_at = models.DateTimeField(auto_now_add=True)
    revision_before = models.PositiveBigIntegerField()
    revision_after = models.PositiveBigIntegerField()
    changed_count = models.PositiveIntegerField()
    changes = models.JSONField(default=list)

    def save(self, *args, **kwargs):
        if not self._state.adding:
            from django.core.exceptions import ValidationError
            raise ValidationError('Журнал сохранений не изменяется.')
        return super().save(*args, **kwargs)


class Motivation2025Input(models.Model):
    """A private immutable input snapshot for one test job; never a live coefficient version."""
    job = models.OneToOneField(MotivationCalculationSchedule, on_delete=models.PROTECT, related_name='recalculation_2025')
    coefficients = models.JSONField()
    source_name = models.CharField(max_length=255)
    source_sha256 = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)



class IntegralPlan2026Calculation(models.Model):
    """Saved private report; no changes to plan inputs or coefficient versions."""
    scenario = models.ForeignKey(SalesPlanScenario, on_delete=models.PROTECT, related_name='integral_2026_calculations')
    coefficient_version = models.ForeignKey(GlobalCoeffVersion, on_delete=models.PROTECT)
    results = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-pk']


class DirectorScenarioComparison(models.Model):
    plan_2025 = models.ForeignKey(SalesPlanScenario, on_delete=models.PROTECT, related_name='director_comparisons_2025')
    plan_2026 = models.ForeignKey(SalesPlanScenario, on_delete=models.PROTECT, related_name='director_comparisons_2026')
    coefficient_version = models.ForeignKey(GlobalCoeffVersion, on_delete=models.PROTECT)
    configuration = models.JSONField()
    results = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-pk']


class CoefficientIteration(models.Model):
    """Private uploaded coefficient inputs and user-reviewed identity mappings."""
    owner = models.ForeignKey('auth.User', on_delete=models.PROTECT)
    payload = models.JSONField()
    mappings = models.JSONField(default=dict)
    confirmed = models.BooleanField(default=False)
    revision = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-pk']


class CoefficientIterationRun(models.Model):
    iteration = models.ForeignKey(CoefficientIteration, on_delete=models.PROTECT, related_name='runs')
    key = models.UUIDField(default=uuid4, unique=True, editable=False)
    state = models.CharField(max_length=16, default='running')
    configuration = models.JSONField()
    inputs = models.JSONField(default=dict)
    results = models.JSONField(default=dict)
    error = models.TextField(blank=True)
    started_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True)

    class Meta:
        ordering = ['-pk']
        constraints = [models.UniqueConstraint(fields=['iteration'], condition=models.Q(state='running'), name='one_running_coefficient_iteration')]


class MainCalculationJob(models.Model):
    """Singleton configuration for the main actuals job (not the Moscow Agent)."""
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    source_job = models.ForeignKey(MotivationCalculationSchedule, on_delete=models.PROTECT, null=True, blank=True)
    owner = models.ForeignKey('auth.User', on_delete=models.PROTECT, null=True, blank=True)
    mode = models.CharField(max_length=10, default='manual', choices=[('manual','Только вручную'),('daily','После успешной подготовки факта'),('once','Однократно')])
    enabled = models.BooleanField(default=False)
    run_at = models.DateTimeField(null=True, blank=True)
    scenario = models.CharField(max_length=12, default='combined', choices=[('combined','Москва + ТТ объединённо'),('separate','Москва и ТТ раздельно')])
    threshold_percent = models.DecimalField(max_digits=7, decimal_places=4, default=1)
    forecast_usd_rub = models.DecimalField(max_digits=16, decimal_places=6, null=True, blank=True)
    last_run = models.ForeignKey('ShareholderCalculation', on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    last_trigger = models.CharField(max_length=160, blank=True)


class ShareholderCalculation(models.Model):
    """Independent actuals-as-of scenario; no changes to ordinary payout runs."""
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    name = models.CharField(max_length=160)
    as_of = models.DateField()
    scenario = models.CharField(max_length=12, choices=[('combined','Москва + ТТ объединённо'),('separate','Москва и ТТ раздельно')])
    quarters = models.JSONField(default=list)
    threshold_percent = models.DecimalField(max_digits=7, decimal_places=4, default=1)
    source_job = models.ForeignKey(MotivationCalculationSchedule, on_delete=models.PROTECT)
    main_job = models.ForeignKey(MainCalculationJob, on_delete=models.PROTECT, null=True, blank=True, related_name="runs")
    configuration = models.JSONField(default=dict)
    state = models.CharField(max_length=16, default='queued')
    stage = models.CharField(max_length=200, default='Ожидает запуска')
    error = models.TextField(blank=True)
    metadata = models.JSONField(default=dict)
    created_by = models.ForeignKey('auth.User', on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True)
    completed_at = models.DateTimeField(null=True)
    is_archived = models.BooleanField('В архиве', default=False, db_index=True)

    class Meta:
        ordering = ['-created_at']


class ShareholderSnapshot(models.Model):
    calculation = models.ForeignKey(ShareholderCalculation, on_delete=models.CASCADE, related_name='chunks')
    mode = models.CharField(max_length=12)
    dataset = models.CharField(max_length=20)
    sequence = models.PositiveIntegerField()
    payload = models.JSONField(default=list)

    class Meta:
        ordering = ['sequence']
        constraints = [models.UniqueConstraint(fields=['calculation','mode','dataset','sequence'], name='share_snapshot_chunk_unique')]


class ShareholderReadRow(models.Model):
    """Indexed immutable report grains; archive chunks remain the audit source."""
    calculation = models.ForeignKey(ShareholderCalculation, on_delete=models.CASCADE)
    chunk = models.ForeignKey(ShareholderSnapshot, on_delete=models.CASCADE)
    position = models.PositiveIntegerField()
    sequence = models.PositiveIntegerField()
    mode = models.CharField(max_length=12)
    dataset = models.CharField(max_length=32)
    subdivision = models.CharField(max_length=255, null=True)
    author = models.CharField(max_length=255, null=True)
    planning = models.CharField(max_length=255, null=True)
    goods = models.CharField(max_length=255, null=True)
    brand = models.CharField(max_length=255, null=True)
    period = models.CharField(max_length=8, blank=True)
    closed_date = models.DateField(null=True)
    channel = models.CharField(max_length=255, null=True)
    partner = models.CharField(max_length=255, null=True)
    payload = models.JSONField(default=dict)

    class Meta:
        abstract = True

class ShareholderPremiumRead(ShareholderReadRow):
    potential_usd = models.DecimalField(max_digits=38, decimal_places=18, null=True)
    potential_rub = models.DecimalField(max_digits=38, decimal_places=18, null=True)
    bonus_usd = models.DecimalField(max_digits=38, decimal_places=18, null=True)
    bonus_rub = models.DecimalField(max_digits=38, decimal_places=18, null=True)
    metrics_ready = models.BooleanField(null=True)
    formula = models.CharField(max_length=255, null=True)
    year_key = models.IntegerField(null=True)
    period_label = models.CharField(max_length=64, null=True)
    paid_usd = models.DecimalField(max_digits=38, decimal_places=18, null=True)
    paid_rub = models.DecimalField(max_digits=38, decimal_places=18, null=True)
    possible_usd = models.DecimalField(max_digits=38, decimal_places=18, null=True)
    possible_rub = models.DecimalField(max_digits=38, decimal_places=18, null=True)
    plan_usd = models.DecimalField(max_digits=38, decimal_places=18, null=True)
    fact_usd = models.DecimalField(max_digits=38, decimal_places=18, null=True)
    quarter_plan = models.DecimalField(max_digits=38, decimal_places=18, null=True)
    quarter_fact = models.DecimalField(max_digits=38, decimal_places=18, null=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['chunk','position'], name='read_premium_position')]
        indexes = [models.Index(fields=['calculation','dataset','subdivision','author'], name='read_premium_identity'),
                   models.Index(fields=['calculation','dataset','mode','period'], name='read_premium_period'),
                   models.Index(fields=['calculation','dataset','planning','goods','brand'], name='read_premium_product')]


class ShareholderForecastRead(ShareholderReadRow):
    metrics_ready = models.BooleanField(null=True)
    minimum_q_usd = models.DecimalField(max_digits=38, decimal_places=18, null=True)
    minimum_y_usd = models.DecimalField(max_digits=38, decimal_places=18, null=True)
    minimum_q_rub = models.DecimalField(max_digits=38, decimal_places=18, null=True)
    minimum_y_rub = models.DecimalField(max_digits=38, decimal_places=18, null=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['chunk','position'], name='read_forecast_position')]
        indexes = [models.Index(fields=['calculation','dataset','subdivision','author'], name='read_forecast_identity'),
                   models.Index(fields=['calculation','dataset','mode','period'], name='read_forecast_period'),
                   models.Index(fields=['calculation','dataset','planning','goods','brand'], name='read_forecast_product')]


class ShareholderPartnerRead(ShareholderReadRow):
    class Meta:
        constraints = [models.UniqueConstraint(fields=['chunk','position'], name='read_partner_position')]
        indexes = [models.Index(fields=['calculation','dataset','subdivision','author'], name='read_partner_identity'),
                   models.Index(fields=['calculation','dataset','mode','period'], name='read_partner_period'),
                   models.Index(fields=['calculation','dataset','planning','goods','brand'], name='read_partner_product'),
                   models.Index(fields=['calculation','dataset','author','partner'], name='read_partner_name')]


class ShareholderDealRead(ShareholderReadRow):
    metrics_ready = models.BooleanField(null=True)
    deal_number = models.CharField(max_length=255, null=True)
    deal_model = models.CharField(max_length=255, null=True)
    shipments = models.DecimalField(max_digits=38, decimal_places=18, null=True)
    quarterly = models.DecimalField(max_digits=38, decimal_places=18, null=True)
    annual = models.DecimalField(max_digits=38, decimal_places=18, null=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['chunk','position'], name='read_deal_position')]
        indexes = [models.Index(fields=['calculation','dataset','subdivision','author'], name='read_deal_identity'),
                   models.Index(fields=['calculation','dataset','mode','period'], name='read_deal_period'),
                   models.Index(fields=['calculation','dataset','planning','goods','brand'], name='read_deal_product'),
                   models.Index(fields=['calculation','dataset','subdivision','closed_date'], name='read_deal_date'),
                   models.Index(fields=['calculation','dataset','partner'], name='read_deal_partner')]


class ShareholderExecutionRead(ShareholderReadRow):
    class Meta:
        constraints = [models.UniqueConstraint(fields=['chunk','position'], name='read_execution_position')]
        indexes = [models.Index(fields=['calculation','dataset','subdivision','author'], name='read_execution_identity'),
                   models.Index(fields=['calculation','dataset','mode','period'], name='read_execution_period'),
                   models.Index(fields=['calculation','dataset','planning','goods','brand'], name='read_execution_product')]


class ShareholderAnnualRead(ShareholderReadRow):
    metrics_ready = models.BooleanField(null=True)
    year_key = models.IntegerField(null=True)
    kind_key = models.CharField(max_length=64, null=True)
    annual_usd = models.DecimalField(max_digits=38, decimal_places=18, null=True)
    annual_rub = models.DecimalField(max_digits=38, decimal_places=18, null=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['chunk','position'], name='read_annual_position')]
        indexes = [models.Index(fields=['calculation','dataset','subdivision','author'], name='read_annual_identity'),
                   models.Index(fields=['calculation','dataset','mode','period'], name='read_annual_period'),
                   models.Index(fields=['calculation','dataset','planning','goods','brand'], name='read_annual_product')]




class CuratorEmployee(models.Model):
    full_name = models.CharField('ФИО куратора', max_length=255, unique=True)
    employee_code = models.CharField('Код куратора', max_length=64, unique=True, default=director_employee_code)
    user = models.OneToOneField('auth.User', null=True, blank=True, on_delete=models.SET_NULL, related_name='motivation_curator')
    is_archived = models.BooleanField('Архив', default=False)
    subdivisions = models.ManyToManyField(Subdivision, related_name='curators', verbose_name='Подразделения')

    included_excluded_2027 = models.ManyToManyField(Subdivision, blank=True, related_name='curator_exceptions_2027', verbose_name='Учитывать исключённые подразделения · 2027')

    def assigned_subdivisions(self):
        # Curators retain physical branches even when the ordinary portal
        # directory hides a branch merged into Moscow.
        return self.subdivisions(manager='all_objects')

    class Meta:
        ordering = ['full_name']
        verbose_name = 'Куратор'
        verbose_name_plural = 'Кураторы'

    def __str__(self):
        return self.full_name


class CuratorCoefficient(DirectorCoefficientBase):
    employee = models.ForeignKey(CuratorEmployee, on_delete=models.PROTECT)
    subdivision = models.ForeignKey(Subdivision, on_delete=models.PROTECT)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['version','employee','subdivision','goods'], name='unique_curator_coefficient'),
            models.CheckConstraint(condition=models.Q(**{f'k{i}__gte': -1 for i in range(5)}, **{f'k{i}__lte': 1 for i in range(5)}), name='curator_coefficient_range'),
        ]

from .premium_distribution_models import PremiumDistribution, PremiumDistributionEvent
from .premium_distribution_models import SalesEmployee

from .premium_distribution_models import PeriodMotivationCoefficient

from .fao_models import FaoWorkflow, FaoReview, FaoDocument, FaoCorrection, FaoPaymentClosure, FaoReviewDocument

from .employee_directory_models import BackOfficeEmployee, PoliticianEmployee, EmployeeDirectoryImport, EmployeeDirectoryImportLock

from .staff_plan_models import StaffPlanCalculation


class CoefficientReportSummary(models.Model):
    calculation = models.ForeignKey(ShareholderCalculation, on_delete=models.CASCADE, related_name='coefficient_summaries')
    subdivision = models.CharField(max_length=255)
    author = models.CharField(max_length=255)
    kind = models.CharField(max_length=32)
    currency = models.CharField(max_length=3)
    payload = models.JSONField(default=dict)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['calculation','subdivision','author','kind','currency'], name='coefficient_summary_identity')]


class CoefficientReportDetail(models.Model):
    summary = models.ForeignKey(CoefficientReportSummary, on_delete=models.CASCADE, related_name='details')
    position = models.PositiveIntegerField()
    payload = models.JSONField(default=list)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['summary','position'], name='coefficient_detail_position')]


class CoefficientReportState(models.Model):
    calculation = models.OneToOneField(ShareholderCalculation, on_delete=models.CASCADE, primary_key=True)
    version = models.CharField(max_length=64)
    configuration = models.JSONField(default=dict)
    prepared_at = models.DateTimeField(auto_now=True)

class ShareholderPeriodRead(models.Model):
    """Uncorrected employee/period facts shared by the three summary reports."""
    calculation = models.ForeignKey(ShareholderCalculation, on_delete=models.CASCADE)
    dataset = models.CharField(max_length=32)
    mode = models.CharField(max_length=12)
    subdivision = models.CharField(max_length=255, null=True)
    author = models.CharField(max_length=255, null=True)
    period = models.CharField(max_length=8)
    year_key = models.IntegerField()
    period_label = models.CharField(max_length=64)
    personal_plan = models.DecimalField(max_digits=38, decimal_places=18, null=True)
    personal_fact = models.DecimalField(max_digits=38, decimal_places=18, null=True)
    rac_numerator = models.DecimalField(max_digits=38, decimal_places=18, null=True)
    rac_weight = models.DecimalField(max_digits=38, decimal_places=18, null=True)
    vrf_numerator = models.DecimalField(max_digits=38, decimal_places=18, null=True)
    vrf_weight = models.DecimalField(max_digits=38, decimal_places=18, null=True)
    prof_numerator = models.DecimalField(max_digits=38, decimal_places=18, null=True)
    prof_weight = models.DecimalField(max_digits=38, decimal_places=18, null=True)
    other_numerator = models.DecimalField(max_digits=38, decimal_places=18, null=True)
    other_weight = models.DecimalField(max_digits=38, decimal_places=18, null=True)
    quarter_plan = models.DecimalField(max_digits=38, decimal_places=18, null=True)
    quarter_fact = models.DecimalField(max_digits=38, decimal_places=18, null=True)
    paid_usd = models.DecimalField(max_digits=38, decimal_places=18)
    paid_rub = models.DecimalField(max_digits=38, decimal_places=18)
    possible_usd = models.DecimalField(max_digits=38, decimal_places=18)
    possible_rub = models.DecimalField(max_digits=38, decimal_places=18)
    potential_usd = models.DecimalField(max_digits=38, decimal_places=18)
    potential_rub = models.DecimalField(max_digits=38, decimal_places=18)
    bonus_usd = models.DecimalField(max_digits=38, decimal_places=18)
    bonus_rub = models.DecimalField(max_digits=38, decimal_places=18)
    adjusted_paid_usd = models.DecimalField(max_digits=38, decimal_places=22, null=True)
    adjusted_paid_rub = models.DecimalField(max_digits=38, decimal_places=22, null=True)
    adjusted_possible_usd = models.DecimalField(max_digits=38, decimal_places=22, null=True)
    adjusted_possible_rub = models.DecimalField(max_digits=38, decimal_places=22, null=True)
    adjusted_bonus_usd = models.DecimalField(max_digits=38, decimal_places=22, null=True)
    adjusted_bonus_rub = models.DecimalField(max_digits=38, decimal_places=22, null=True)
    adjusted_potential_usd = models.DecimalField(max_digits=38, decimal_places=22, null=True)
    adjusted_potential_rub = models.DecimalField(max_digits=38, decimal_places=22, null=True)
    closing_factor = models.DecimalField(max_digits=12, decimal_places=4, null=True)
    explanation = models.JSONField(default=dict)

    class Meta:
        indexes = [models.Index(fields=['calculation','dataset','subdivision','author'],name='period_read_employee'),
                   models.Index(fields=['calculation','dataset','period'],name='period_read_scope')]


class DistributionPaymentRead(models.Model):
    batch = models.ForeignKey(PremiumDistribution,on_delete=models.CASCADE,related_name='prepared_payments')
    revision = models.PositiveIntegerField()
    kind = models.CharField(max_length=32)
    author = models.CharField(max_length=255)
    payment = models.DecimalField(max_digits=28,decimal_places=2)
    bonus = models.DecimalField(max_digits=28,decimal_places=2)

    class Meta:
        indexes = [models.Index(fields=['batch','revision','kind'],name='allocation_read_revision')]
