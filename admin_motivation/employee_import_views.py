from uuid import UUID
from datetime import timedelta
from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied,ValidationError
from django.http import Http404,HttpResponse
from django.shortcuts import get_object_or_404,redirect,render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods
from base.access import can_access,role_for,ADMIN,REPORT_ROLES
from .models import PoliticianEmployee,EmployeeDirectoryImport
from .services import employee_name_import as service


@require_http_methods(['GET','POST'])
def import_names(request,kind):
    if kind not in service.KINDS:raise Http404
    if not can_access(request.user,'motivation_editor'):raise PermissionDenied
    title,_,back=service.KINDS[kind]
    if request.method=='GET' and request.GET.get('template'):
        response=HttpResponse(service.template(),content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response['Content-Disposition']='attachment; filename="employee-names.xlsx"'
        return response
    batch=None
    token=request.POST.get('batch') if request.method=='POST' else request.GET.get('batch')
    if token:
        try:token=UUID(token)
        except (ValueError,TypeError):raise Http404
        batch=get_object_or_404(EmployeeDirectoryImport,pk=token,owner=request.user,kind=kind)
    if request.method=='POST':
        try:
            action=request.POST.get('action')
            if action=='preview':
                rows,duplicates=service.read_rows(request.FILES.get('file'))
                batch=EmployeeDirectoryImport.objects.create(kind=kind,owner=request.user,file_name=request.FILES['file'].name[:255],rows=rows,duplicates=duplicates)
                return redirect(reverse('motivation_employee_import',args=[kind])+'?batch='+str(batch.pk))
            if action=='apply' and batch:
                if request.POST.get('confirm')!='yes':raise ValidationError('Подтвердите загрузку в выбранный справочник.')
                if timezone.now()-batch.created_at>timedelta(days=1) and not batch.applied_at:
                    raise ValidationError('Предпросмотр устарел. Загрузите файл заново.')
                result=service.apply(batch)
                messages.success(request,f"Добавлено записей: {result['added']}. Добавлено привязок к филиалу: {result['assigned']}. Уже были в справочнике: {result['existing']}.")
                return redirect(reverse('motivation_employee_import',args=[kind])+'?batch='+str(batch.pk))
            raise ValidationError('Выберите файл для предварительного просмотра.')
        except ValidationError as error:messages.error(request,'; '.join(error.messages))
    rows=service.preview(kind,batch.rows) if batch and not batch.applied_at else []
    return render(request,'admin_motivation/employee_name_import.html',dict(kind=kind,title=title,back_url=reverse(back),batch=batch,rows=rows,
        has_errors=any(r['error'] for r in rows),new_count=sum(r['action']=='create' for r in rows),assign_count=sum(r['action']=='assign' for r in rows),
        history=EmployeeDirectoryImport.objects.filter(owner=request.user,kind=kind).order_by('-created_at')[:10]))


class PoliticianForm(forms.ModelForm):
    class Meta:
        model=PoliticianEmployee
        fields=['full_name','position','subdivisions','deal_author','user','started_on','ended_on','is_archived','note']
        widgets={'started_on':forms.DateInput(attrs={'type':'date'},format='%Y-%m-%d'),'ended_on':forms.DateInput(attrs={'type':'date'},format='%Y-%m-%d')}

    def clean(self):
        data=super().clean()
        name=' '.join(data.get('full_name','').split());data['full_name']=name
        if any(service.name_key(p.full_name)==service.name_key(name) for p in PoliticianEmployee.objects.exclude(pk=self.instance.pk)):
            self.add_error('full_name','Такой сотрудник уже есть в справочнике. Добавьте ему нужные филиалы.')
        if data.get('started_on') and data.get('ended_on') and data['started_on']>data['ended_on']:
            self.add_error('ended_on','Дата окончания раньше даты начала.')
        return data


@require_http_methods(['GET','POST'])
def politicians(request):
    if not can_access(request.user,'motivation') or role_for(request.user,'motivation') in REPORT_ROLES:raise PermissionDenied
    can_edit=can_access(request.user,'motivation_editor')
    if request.method=='POST' and not can_edit:raise PermissionDenied
    if request.method=='POST' and request.POST.get('action') in ('delete','restore'):
        pk=request.POST.get('employee','')
        if not pk.isascii() or not pk.isdigit():raise Http404
        target=get_object_or_404(PoliticianEmployee,pk=pk)
        if request.POST.get('confirm')!='yes':
            messages.error(request,'Подтвердите действие с сотрудником.')
        else:
            target.is_archived=request.POST['action']=='delete'
            target.save(update_fields=['is_archived'])
            messages.success(request,'Сотрудник удалён из действующих и перенесён в архив. История расчётов сохранена.' if target.is_archived else 'Сотрудник восстановлен в действующих.')
        return redirect('motivation_politicians')
    person=get_object_or_404(PoliticianEmployee,pk=request.GET['employee']) if request.GET.get('employee') else None
    form=PoliticianForm(request.POST or None,instance=person) if can_edit else None
    if form is not None and role_for(request.user,'motivation')!=ADMIN:form.fields.pop('user')
    if request.method=='POST' and form.is_valid():
        form.save();messages.success(request,'Сотрудник сохранён. Права доступа и расчётные данные не изменены.')
        return redirect('motivation_politicians')
    query=request.GET.get('name','').strip().casefold()
    archived=request.GET.get('archived')=='1'
    people=[p for p in PoliticianEmployee.objects.filter(is_archived=archived).prefetch_related('subdivisions') if query in p.full_name.casefold()]
    return render(request,'admin_motivation/politicians.html',dict(form=form,people=people,can_edit=can_edit,archived=archived,name_query=request.GET.get('name','')))
