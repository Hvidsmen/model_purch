"""Names imported into one chosen motivation directory; no automatic access grants."""
import uuid
from django.conf import settings
from django.db import models


class PoliticianEmployee(models.Model):
    full_name = models.CharField('ФИО', max_length=255)
    employee_code = models.CharField('Код сотрудника', max_length=64, unique=True, default=uuid.uuid4, editable=False)
    position = models.CharField('Должность', max_length=255, blank=True)
    subdivisions = models.ManyToManyField('admin_motivation.Subdivision', blank=True, related_name='politicians', verbose_name='Филиалы')
    deal_author = models.CharField('Автор сделки в отчёте', max_length=255, blank=True)
    user = models.OneToOneField(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='motivation_politician_employee', verbose_name='Учётная запись портала')
    started_on = models.DateField('Дата начала участия', null=True, blank=True)
    ended_on = models.DateField('Дата окончания участия', null=True, blank=True)
    is_archived = models.BooleanField('В архиве', default=False)
    note = models.TextField('Комментарий', blank=True)

    class Meta:
        ordering = ['full_name', 'pk']
        verbose_name = 'Политик'
        verbose_name_plural = 'Политики'

    def __str__(self):
        return self.full_name


class EmployeeDirectoryImport(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    kind = models.CharField(max_length=16)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    file_name = models.CharField(max_length=255)
    rows = models.JSONField(default=list)
    duplicates = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    applied_at = models.DateTimeField(null=True, blank=True)
    result = models.JSONField(default=dict)


class EmployeeDirectoryImportLock(models.Model):
    kind = models.CharField(max_length=16, primary_key=True)


class BackOfficeEmployee(models.Model):
    full_name = models.CharField(max_length=255)
    personnel_number = models.CharField(max_length=64, blank=True)
    subdivision = models.ForeignKey('admin_motivation.Subdivision', on_delete=models.PROTECT, null=True, blank=True)
    started_on = models.DateField(null=True, blank=True)
    ended_on = models.DateField(null=True, blank=True)
    is_archived = models.BooleanField(default=False)
    user = models.OneToOneField(settings.AUTH_USER_MODEL, null=True, blank=True,
                                on_delete=models.SET_NULL, related_name='motivation_backoffice_employee')

    class Meta:
        ordering = ['full_name', 'pk']
        constraints = [models.UniqueConstraint(fields=['subdivision', 'full_name'], name='unique_backoffice_employee_name')]

    def __str__(self):
        return self.full_name
