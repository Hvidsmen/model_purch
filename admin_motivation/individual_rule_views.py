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


def recipient_catalog():
    from .services.active_directors import bindings
    result={kind:{} for kind in rules.KINDS}
    for kind,model in (('Директора',DirectorEmployee),('Кураторы',CuratorEmployee)):
        for name in model.objects.filter(is_archived=False).values_list('full_name',flat=True):
            if name:result[kind].setdefault(name,set())
    for row in bindings():
        result['Директора'].setdefault(row['full_name'],set()).add(row['subdivision'])
    through=CuratorEmployee.subdivisions.through
    for name,branch in through.objects.filter(curatoremployee__is_archived=False).values_list('curatoremployee__full_name','subdivision__subdivision_key'):
        result['Кураторы'].setdefault(name,set()).add(branch)
    return {kind:[{'name':name,'branches':sorted(branches)} for name,branches in sorted(people.items())] for kind,people in result.items()}


def available_channels(saved=()):
    # Chanel describes branches and may contain only «Дилерский». Calculation
    # exclusions also use codes such as ДПП, independent of that directory.
    from .models import MotivationChannelExclusion
    from .services.motivation_exclusions import DEFAULT_RULES,normalize
    values=[value for dimension,kind,value in DEFAULT_RULES if dimension=='channel']
    values.extend(MotivationChannelExclusion.objects.values_list('value',flat=True))
    values.extend(Chanel.objects.values_list('chanel_name',flat=True))
    values.extend(saved)
    unique={}
    for value in values:
        value=str(value or '').strip()
        if value:unique.setdefault(normalize(value,'channel'),value)
    return sorted(unique.values())


class RuleForm(forms.Form):
    id=forms.CharField(required=False,widget=forms.HiddenInput)
    kind=forms.ChoiceField(label='Вид мотивации',choices=[(kind,kind) for kind in rules.KINDS])
    author=forms.ChoiceField(label='Сотрудник')
    subdivision=forms.ChoiceField(label='Подразделение',required=False)
    date_from=forms.DateField(label='Начало действия',widget=forms.DateInput(attrs={'type':'date'},format='%Y-%m-%d'))
    date_to=forms.DateField(label='Окончание действия',required=False,widget=forms.DateInput(attrs={'type':'date'},format='%Y-%m-%d'),help_text='Включительно. Можно оставить пустым.')
    planning_groups=forms.MultipleChoiceField(label='Разрешённые группы планов продаж',required=False,widget=forms.CheckboxSelectMultiple,help_text='Пустой выбор — все группы без ограничения.')
    excluded_channels=forms.MultipleChoiceField(label='Исключённые каналы',required=False,widget=forms.CheckboxSelectMultiple,help_text='Пустой выбор — ничего не исключать.')
    extra_channels=forms.CharField(label='Другие каналы',required=False,max_length=2000,help_text='Если нужного канала нет в списке, укажите его код через запятую или с новой строки.',widget=forms.Textarea(attrs={'rows':2,'placeholder':'Коды каналов'}))

    def __init__(self,*args,**kwargs):
        catalog=kwargs.pop('catalog',None);saved=kwargs.pop('known_channels',())
        super().__init__(*args,**kwargs)
        self.recipient_catalog=catalog if catalog is not None else recipient_catalog()
        kind=self.data.get(self.add_prefix('kind')) if self.is_bound else self.initial.get('kind','Директора')
        self.initial.setdefault('kind',kind)
        people=self.recipient_catalog.get(kind,[])
        self.fields['author'].choices=[('','Выберите сотрудника'),*[(row['name'],row['name']) for row in people]]
        author=self.data.get(self.add_prefix('author')) if self.is_bound else self.initial.get('author','')
        branches=next((row['branches'] for row in people if row['name']==author),[])
        self.branches=branches
        self.fields['subdivision'].choices=[('','Выберите подразделение'),*[(name,name) for name in branches]]
        if len(branches)==1:
            self.initial['subdivision']=branches[0]
            self.fields['subdivision'].disabled=True
            self.fields['subdivision'].help_text='Подставлено из привязок сотрудника.'
        else:
            self.fields['subdivision'].help_text='Выберите из закреплённых подразделений.' if branches else 'Подразделение появится после выбора сотрудника.'
        self.fields['planning_groups'].choices=[(name,name) for name in Goods.objects.order_by('planning_group_sales').values_list('planning_group_sales',flat=True).distinct() if name]
        channels=available_channels([*saved,*self.initial.get('excluded_channels',[])])
        self.fields['excluded_channels'].choices=[(name,name) for name in channels]
        for field in ('planning_groups','excluded_channels'):
            values={name for name,label in self.fields[field].choices}
            values.update(self.initial.get(field,[]))
            self.fields[field].choices=[(name,name) for name in sorted(values)]

    def clean(self):
        data=super().clean()
        if data.get('date_to') and data.get('date_from') and data['date_to']<data['date_from']:self.add_error('date_to','Окончание раньше начала.')
        submitted=self.data.get(self.add_prefix('subdivision')) if self.is_bound else None
        if self.fields['subdivision'].disabled and submitted and submitted not in self.branches:
            self.add_error('subdivision','Привязка сотрудника изменилась или подразделение ему не назначено. Обновите страницу.')
        if data.get('author') and not data.get('subdivision') and 'subdivision' not in self.errors:
            self.add_error('subdivision','Выберите закреплённое подразделение.' if self.branches else 'Сначала закрепите сотрудника за подразделением в справочнике.')
        if data.get('extra_channels'):
            import re
            from .services.motivation_exclusions import normalize
            channels=list(data.get('excluded_channels',[]));seen={normalize(value,'channel') for value in channels}
            for value in re.split(r'[,;\r\n]+',data['extra_channels']):
                value=normalize(value,'channel')
                if len(value)>255:self.add_error('extra_channels','Код канала не должен быть длиннее 255 символов.');continue
                if value and value not in seen:channels.append(value);seen.add(value)
            data['excluded_channels']=channels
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
    if request.method=='GET':
        for key in ('author','kind'):
            if request.GET.get(key):initial[key]=request.GET[key]
    edit=request.POST.get('id') if request.method=='POST' else request.GET.get('edit')
    if edit:
        row=next((row for row in version.individual_rules if row['id']==edit),None)
        if row is None:
            from django.http import Http404
            raise Http404
        initial={**row,'date_from':row['from'],'date_to':row.get('to')}
    form=RuleForm(request.POST if request.method=='POST' and request.POST.get('action')!='delete' else None,initial=initial,known_channels=[channel for row in version.individual_rules for channel in row.get('excluded_channels',[])])
    def context():
        return dict(selected_version=version,versions=versions,form=form,rules=version.individual_rules,editable=version.is_editable and can_access(request.user,'motivation_editor'),recipient_catalog=form.recipient_catalog,editing=bool(edit))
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
            else:return render(request,'admin_motivation/individual_rules.html',context())
            messages.success(request,'Индивидуальные правила сохранены в черновике.')
            return redirect(reverse('motivation_individual_rules')+'?version='+str(version.pk))
        except ValidationError as error:form.add_error(None,error)
    return render(request,'admin_motivation/individual_rules.html',context())
