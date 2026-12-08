from datetime import date
from django import forms
from django.core.exceptions import ValidationError,PermissionDenied
from django.contrib import messages
from django.shortcuts import get_object_or_404,redirect,render
from django.urls import reverse
from django.views.decorators.http import require_http_methods
from base.access import can_access,role_for,ADMIN,MODELER,DIRECTOR,FINANCIER,MOTIVATION_VIEWER
from .models import GlobalCoeffVersion,Subdivision,Goods,Chanel,DirectorEmployee,CuratorEmployee
from .services import individual_rules as rules


class RuleForm(forms.Form):
    id=forms.CharField(required=False,widget=forms.HiddenInput)
    author=forms.ChoiceField(label='Сотрудник')
    kind=forms.ChoiceField(label='Вид мотивации',choices=[(kind,kind) for kind in rules.KINDS])
    subdivision=forms.ChoiceField(label='Подразделение')
    date_from=forms.DateField(label='Начало действия',widget=forms.DateInput(attrs={'type':'date'},format='%Y-%m-%d'))
    date_to=forms.DateField(label='Окончание действия включительно',required=False,widget=forms.DateInput(attrs={'type':'date'},format='%Y-%m-%d'))
    planning_groups=forms.MultipleChoiceField(label='Разрешённые группы планов продаж',required=False,widget=forms.CheckboxSelectMultiple,help_text='Пустой выбор — все группы.')
    excluded_channels=forms.MultipleChoiceField(label='Исключённые каналы',required=False,widget=forms.CheckboxSelectMultiple,help_text='Пустой выбор — ничего не исключать.')
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        names=set(DirectorEmployee.objects.filter(is_archived=False).values_list('full_name',flat=True))
        names.update(CuratorEmployee.objects.filter(is_archived=False).values_list('full_name',flat=True))
        self.fields['author'].choices=[('','Выберите сотрудника'),*[(name,name) for name in sorted(name for name in names if name)]]
        self.fields['subdivision'].choices=[('','Выберите подразделение'),*[(name,name) for name in Subdivision.all_objects.order_by('subdivision_key').values_list('subdivision_key',flat=True).distinct()]]
        self.fields['planning_groups'].choices=[(name,name) for name in Goods.objects.order_by('planning_group_sales').values_list('planning_group_sales',flat=True).distinct() if name]
        self.fields['excluded_channels'].choices=[(name,name) for name in Chanel.objects.order_by('chanel_name').values_list('chanel_name',flat=True).distinct() if name]
        for field in ('planning_groups','excluded_channels'):
            values={name for name,label in self.fields[field].choices}
            values.update(self.initial.get(field,[]))
            self.fields[field].choices=[(name,name) for name in sorted(values)]
    def clean(self):
        data=super().clean()
        if data.get('date_to') and data.get('date_from') and data['date_to']<data['date_from']:self.add_error('date_to','Окончание раньше начала.')
        if data.get('kind')=='Директора' and data.get('author') and data.get('subdivision'):
            from .services.active_directors import bindings
            from .services.subdivision_aliases import canonical,mapping
            branch=canonical(data['subdivision'],mapping())
            if not any(row['full_name']==data['author'] and row['subdivision']==branch for row in bindings()):self.add_error('author','Директор не привязан к выбранному подразделению.')
        if data.get('kind')=='Кураторы' and data.get('author') and data.get('subdivision') and not CuratorEmployee.objects.filter(is_archived=False,full_name=data['author'],subdivisions__subdivision_key=data['subdivision']).exists():self.add_error('author','Куратор не привязан к выбранному подразделению.')
        return data


@require_http_methods(['GET','POST'])
def workspace(request):
    if role_for(request.user,'motivation') not in (ADMIN,MODELER,DIRECTOR,FINANCIER,MOTIVATION_VIEWER):raise PermissionDenied
    from .coverage_views import versions_for
    versions=versions_for(request.user)
    value=request.POST.get('version') if request.method=='POST' else request.GET.get('version')
    version=get_object_or_404(versions,pk=value) if value else versions.first()
    if version is None:
        from django.http import Http404
        raise Http404('Создайте версию коэффициентов.')
    initial={'date_from':version.effective_from}
    edit=request.POST.get('id') if request.method=='POST' else request.GET.get('edit')
    if edit:
        row=next((row for row in version.individual_rules if row['id']==edit),None)
        if row is None:
            from django.http import Http404
            raise Http404
        initial={**row,'date_from':row['from'],'date_to':row.get('to')}
    form=RuleForm(request.POST if request.method=='POST' and request.POST.get('action')!='delete' else None,initial=initial)
    if request.method=='POST':
        if not can_access(request.user,'motivation_editor'):raise PermissionDenied
        try:
            if request.POST.get('action')=='delete':
                rules.save(request.user,version.pk,request.POST.get('revision'),delete_id=request.POST.get('rule_id'))
            elif form.is_valid():
                data=form.cleaned_data
                row={key:data[key] for key in ('id','author','kind','subdivision','planning_groups','excluded_channels')}
                row.update({'from':data['date_from'].isoformat(),'to':data['date_to'].isoformat() if data['date_to'] else ''})
                rules.save(request.user,version.pk,request.POST.get('revision'),row=row)
            else:return render(request,'admin_motivation/individual_rules.html',dict(selected_version=version,versions=versions,form=form,rules=version.individual_rules,editable=version.is_editable))
            messages.success(request,'Индивидуальные правила сохранены в черновике.')
            return redirect(reverse('motivation_individual_rules')+'?version='+str(version.pk))
        except ValidationError as error:form.add_error(None,error)
    return render(request,'admin_motivation/individual_rules.html',dict(selected_version=version,versions=versions,form=form,rules=version.individual_rules,editable=version.is_editable and can_access(request.user,'motivation_editor')))
