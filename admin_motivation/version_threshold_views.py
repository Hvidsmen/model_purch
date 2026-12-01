from decimal import Decimal,InvalidOperation
from django.contrib import messages
from django.core.exceptions import PermissionDenied,ValidationError
from django.db import transaction
from django.shortcuts import redirect,get_object_or_404
from django.urls import reverse
from django.views.decorators.http import require_POST
from base.access import can_access
from .services.directors import lock_editable
from .models import touch_version,GlobalCoeffVersion


@require_POST
@transaction.atomic
def save(request):
    if not can_access(request.user,'motivation_editor'):raise PermissionDenied
    version=get_object_or_404(GlobalCoeffVersion,pk=request.POST.get('version'))
    try:
        version=lock_editable(version.pk)
        if str(version.revision)!=request.POST.get('revision'):raise ValidationError('Версия изменилась. Обновите страницу.')
        try:value=Decimal(request.POST.get('threshold_percent','').replace(',','.'))/100
        except (InvalidOperation,ValueError):raise ValidationError('Укажите порог от 0 до 100%.')
        if not value.is_finite() or not 0<=value<=1 or value!=value.quantize(Decimal('.00000001')):
            raise ValidationError('Порог: от 0 до 100%, до шести знаков после запятой.')
        version.payout_threshold=value;version.save(update_fields=['payout_threshold']);touch_version(version.pk)
        messages.success(request,'Порог выплаты сохранён в версии. Для применения утвердите и выгрузите версию, обновите задания расчёта.')
    except ValidationError as error:messages.error(request,'; '.join(error.messages))
    return redirect(reverse('global_coeff_admin_motivation')+'?version='+str(version.pk))
