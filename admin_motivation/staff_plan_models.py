from django.conf import settings
from django.db import models


class StaffPlanCalculation(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    plan = models.ForeignKey('admin_motivation.SalesPlanScenario', on_delete=models.PROTECT)
    version = models.ForeignKey('admin_motivation.GlobalCoeffVersion', on_delete=models.PROTECT)
    inputs = models.JSONField(default=dict)
    result = models.JSONField(default=dict)

    class Meta:
        ordering = ['-pk']
