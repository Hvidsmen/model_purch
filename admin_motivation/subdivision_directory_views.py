"""Portal subdivision reference and source identities."""
from django import forms
from django.contrib import messages
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods
from base.access import can_access, motivation_editor_required
from .models import Subdivision
from .services.subdivision_scope import included


class SubdivisionCreateForm(forms.ModelForm):
    subdivision_key=forms.CharField(label='Исходный ключ (SubdivisionKey)',max_length=255,required=False,
        help_text='Если не заполнен, используется название подразделения.')
    subdivision_global=forms.CharField(label='Глобальное подразделение',max_length=255,required=False,
        help_text='Если не заполнено, используется название подразделения.')

    class Meta:
        model=Subdivision
        fields=('subdivision_name','subdivision_key','subdivision_global','chanel')
        labels={'subdivision_name':'Название подразделения (SubdivisionName)','chanel':'Канал'}

    def clean(self):
        data=super().clean()
        name=data.get('subdivision_name','').strip()
        key=data.get('subdivision_key') or name
        data['subdivision_key']=key
        data['subdivision_global']=data.get('subdivision_global') or name
        if key and any(existing.strip().casefold()==key.casefold() for existing in Subdivision.all_objects.values_list('subdivision_key',flat=True)):
            self.add_error('subdivision_key','Подразделение с таким ключом уже существует, в том числе среди объединённых.')
        return data


@require_http_methods(['GET','POST'])
def directory(request):
    motivation_editor_required(request)
    form=SubdivisionCreateForm(request.POST if request.method=='POST' else None)
    if request.method=='POST' and form.is_valid():
        try:
            with transaction.atomic():
                branch=form.save()
        except IntegrityError:
            form.add_error('subdivision_key','Такой ключ уже существует. Обновите справочник.')
        else:
            messages.success(request,f'Подразделение «{branch}» добавлено.')
            return redirect('motivation_subdivision_directory')
    query=request.GET.get('q','').strip()
    rows=Subdivision.all_objects.select_related('chanel','merged_into').order_by('subdivision_name','subdivision_key')
    if query:
        rows=rows.filter(Q(subdivision_key__icontains=query)|Q(subdivision_name__icontains=query)|Q(chanel__chanel_name__icontains=query))
    rows=list(rows)
    for row in rows:
        row.excluded_from_motivation=not included(row.subdivision_name)
    return render(request,'admin_motivation/subdivision_directory.html',{
        'form':form,'can_create':can_access(request.user,'motivation_editor'),'subdivisions':rows,'search':query,'skip_motivation_workflow':True,
    })
