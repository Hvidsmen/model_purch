"""Preview and explicitly confirm a roster-complete curator coefficient import."""
from django.contrib import messages
from django.core import signing
from django.core.exceptions import PermissionDenied,ValidationError
from django.http import FileResponse
from django.shortcuts import render,redirect
from django.urls import reverse
from django.views.decorators.http import require_http_methods
from base.access import can_access
from .services import curator_matrix_import as service
from .services.version_context import version_context

SALT='curator-matrix-preview-v1'


@require_http_methods(['GET','POST'])
def page(request):
    if not can_access(request.user,'motivation_editor'):raise PermissionDenied
    context=version_context(request);version=context['selected_version']
    context.update(sheet=service.SHEET,plan=None)
    if request.method=='GET' and request.GET.get('export')=='1':
        try:
            if not version:raise ValidationError('Выберите версию коэффициентов.')
            return FileResponse(service.workbook(version),as_attachment=True,filename=f'curator-coefficients-v{version.pk}.xlsx')
        except ValidationError as exc:context['error']=' '.join(exc.messages)
    if request.method=='POST':
        try:
            if not version or not version.is_editable:raise ValidationError('Загрузка доступна только в последнем черновике.')
            if request.POST.get('action')=='apply':
                payload=signing.loads(request.POST.get('preview_token',''),salt=SALT,max_age=1800)
                if payload['actor']!=request.user.pk or payload['version']!=version.pk:raise PermissionDenied
                if request.POST.get('confirm')!='yes':raise ValidationError('Подтвердите загрузку после просмотра ставок и обеих проверок состава.')
                result=service.apply(request.user,version.pk,payload['revision'],payload['parsed'],payload['roster'])
                messages.success(request,f"Коэффициенты кураторов загружены: новых строк {result['created']}, изменено {result['updated']}. Кураторы и назначения не изменены.")
                return redirect(reverse('motivation_curator_coefficients')+'?version='+str(version.pk))
            upload=request.FILES.get('file')
            if not upload:raise ValidationError('Выберите файл XLSX.')
            parsed=service.parse(upload);plan=service.resolve(version,parsed)
            context.update(plan=plan,preview_token=signing.dumps(dict(actor=request.user.pk,version=version.pk,revision=version.revision,roster=plan['roster'],parsed=parsed),salt=SALT,compress=True))
        except (ValidationError,signing.BadSignature,KeyError,TypeError,ValueError) as exc:
            context['error']='; '.join(exc.messages) if isinstance(exc,ValidationError) else 'Предварительная проверка устарела или повреждена. Загрузите файл заново.'
    return render(request,'admin_motivation/curator_matrix_import.html',context)
