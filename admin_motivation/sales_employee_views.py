from django import forms
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404,redirect,render
from django.views.decorators.http import require_http_methods
from base.access import role_for,ADMIN,MODELER,DIRECTOR,BRANCH_DIRECTOR
from .models import BackOfficeEmployee,SalesEmployee,Subdivision,PremiumDistribution
from .services.premium_distribution import branches,authorize


class EmployeeForm(forms.ModelForm):
    class Meta:
        model=SalesEmployee
        fields=['full_name','personnel_number','subdivision','started_on','ended_on','is_archived','user']
        labels={'full_name':'ФИО','personnel_number':'Табельный номер','subdivision':'Подразделение','started_on':'Дата начала работы','ended_on':'Дата окончания работы','is_archived':'В архиве','user':'Учётная запись портала'}
        widgets={'started_on':forms.DateInput(attrs={'type':'date'},format='%Y-%m-%d'),'ended_on':forms.DateInput(attrs={'type':'date'},format='%Y-%m-%d')}

    def __init__(self,*args,user,**kwargs):
        super().__init__(*args,**kwargs)
        allowed=None if role_for(user,'motivation')==MODELER else branches(user,write=True)
        self.fields['subdivision'].queryset=Subdivision.objects.all() if allowed is None else Subdivision.objects.filter(subdivision_key__in=allowed)
        if allowed is not None and self._meta.model is BackOfficeEmployee:
            self.fields['subdivision'].required = True
        if role_for(user,'motivation')!=ADMIN:self.fields.pop('user')

    def clean(self):
        data=super().clean()
        name=' '.join(data.get('full_name','').split());data['full_name']=name
        if data.get('started_on') and data.get('ended_on') and data['started_on']>data['ended_on']:self.add_error('ended_on','Окончание работы раньше начала.')
        if data.get('subdivision'):
            duplicate=self._meta.model.objects.filter(subdivision=data['subdivision'],full_name__iexact=name).exclude(pk=self.instance.pk)
            if duplicate.exists():self.add_error('full_name','Такой сотрудник уже есть в подразделении.')
        if self.instance.pk and self._meta.model is SalesEmployee:
            old=SalesEmployee.objects.get(pk=self.instance.pk)
            if name!=old.full_name or data.get('subdivision')!=old.subdivision:
                used=any(any(r.get('employee_id')==old.pk or r.get('author')==old.full_name for r in batch.rows) for batch in PremiumDistribution.objects.filter(subdivision=old.subdivision))
                if used:self.add_error(None,'Сотрудник уже участвует в распределениях: ФИО и подразделение сохраняются для связи с историей. Можно изменить даты, табельный номер и статус.')
        return data


class BackOfficeForm(EmployeeForm):
    class Meta(EmployeeForm.Meta):
        model = BackOfficeEmployee


@require_http_methods(['GET','POST'])
def directory(request, backoffice=False):
    form_class = BackOfficeForm if backoffice else EmployeeForm
    route = 'motivation_backoffice_employees' if backoffice else 'motivation_sales_employees'
    allowed=None if role_for(request.user,'motivation')==MODELER else branches(request.user)
    can_edit=role_for(request.user,'motivation') in (ADMIN,MODELER,DIRECTOR,BRANCH_DIRECTOR)
    people=form_class._meta.model.objects.select_related('subdivision').all()
    if allowed is not None:people=people.filter(subdivision__subdivision_key__in=allowed)
    employee=get_object_or_404(people,pk=request.GET['employee']) if request.GET.get('employee') else None
    if request.method=='POST' and not can_edit:raise PermissionDenied
    form=form_class(request.POST if request.method == "POST" else None,user=request.user,instance=employee) if can_edit else None
    if request.method=='POST' and form.is_valid():
        if employee and role_for(request.user,'motivation')!=MODELER:authorize(request.user,employee.subdivision,write=True)
        form.save()
        return redirect(route)
    return render(request,'admin_motivation/distribution/employees.html',{'backoffice':backoffice,'route':route,'form':form,'people':people,'can_edit':can_edit})
