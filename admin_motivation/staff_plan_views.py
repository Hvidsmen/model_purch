from io import BytesIO
from decimal import Decimal
from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import FileResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods
from base.access import can_access
from .models import GlobalCoeffVersion, SalesPlanScenario, StaffPlanCalculation
from .services.staff_plan import calculate


class RunForm(forms.Form):
    plan = forms.ModelChoiceField(label='Загруженный план продаж',queryset=SalesPlanScenario.objects.none())
    version = forms.ModelChoiceField(label='Версия коэффициентов',queryset=GlobalCoeffVersion.objects.none())
    quarter_share = forms.DecimalField(label='Квартальная доля, %',initial=80,min_value=0,max_value=100,decimal_places=6)

    usd_rub = forms.DecimalField(label='Курс USD/RUB',min_value=Decimal('0.000001'),max_value=1000000,decimal_places=6,help_text='Курс для перевода премии в рубли; сохраняется в расчёте.')

    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.fields['plan'].queryset=SalesPlanScenario.objects.filter(is_deleted=False,lines__plan_date__year=2027).distinct()
        self.fields['version'].queryset=GlobalCoeffVersion.objects.exclude(status='superseded').order_by('-effective_from','-pk')


@require_http_methods(['GET','POST'])
def page(request,pk=None):
    if not can_access(request.user,'motivation_editor'):
        raise PermissionDenied
    run=get_object_or_404(StaffPlanCalculation,pk=pk) if pk else None
    form=RunForm(request.POST if request.method=='POST' else None)
    if request.method=='POST' and form.is_valid():
        try:
            if request.POST.get('action')=='reload_plan':
                from .services.sales_plans import load_plan
                load_plan(form.cleaned_data['plan'].pk,curator_2027=True)
                messages.success(request,'План обновлён с персональными исключениями 2027. Выберите параметры и запустите расчёт.')
                return redirect('motivation_staff_plan')
            run=calculate(form.cleaned_data['plan'].pk,form.cleaned_data['version'].pk,request.user,form.cleaned_data['quarter_share'],usd_rub=form.cleaned_data['usd_rub'])
        except ValidationError as error:
            form.add_error(None,error)
        else:
            return redirect('motivation_staff_plan_result',pk=run.pk)
    if request.GET.get('excel') and run:
        return excel(run)
    return render(request,'admin_motivation/staff_plan.html',dict(form=form,run=run,
        runs=StaffPlanCalculation.objects.select_related('plan','version')[:20]))


def excel(run):
    from openpyxl import Workbook
    book=Workbook();sheet=book.active;sheet.title='Мотивация 2027'
    sheet.append(['План',run.inputs['plan_title'],'Коэффициенты',run.inputs['version_title']])
    sheet.append(['При выполнении плана на 100%, USD и RUB','Квартальная доля, %',run.inputs['quarter_share'],'Курс USD/RUB',run.inputs.get('usd_rub','Не задан в старом расчёте')])
    sheet.append(['Вид мотивации','Подразделение','Сотрудник','План, USD','I квартал, USD','II квартал, USD','III квартал, USD','IV квартал, USD','Годовая часть, USD','Всего, USD','I квартал, RUB','II квартал, RUB','III квартал, RUB','IV квартал, RUB','Годовая часть, RUB','Всего, RUB','Статус'])
    for row in run.result['rows']:
        sheet.append([row['kind'],row.get('display_subdivision',row['subdivision']),row['name'],Decimal(row['plan']),
            *map(Decimal,row['quarters']),Decimal(row['annual']),Decimal(row['total']),
            *([Decimal(v) for v in row['quarters_rub']] if 'quarters_rub' in row else [None]*4),
            Decimal(row['annual_rub']) if 'annual_rub' in row else None,
            Decimal(row['total_rub']) if 'total_rub' in row else None,row['status']])
    sheet.freeze_panes='D4';sheet.auto_filter.ref=f'A3:Q{sheet.max_row}'
    warnings=book.create_sheet('Проверки');warnings.append(['Замечания'])
    for warning in run.result['warnings']:warnings.append([warning])
    details=book.create_sheet('Расшифровка')
    details.append(['Строка плана','Дата','Вид','Подразделение','Сотрудник','План, USD','Мотивация, USD','Мотивация, RUB','K0–K4','База O0–O4','Нет коэффициентов'])
    for row in run.result['details']:
        details.append([row['line_id'],row['date'],row['kind'],row.get('display_subdivision',row['subdivision']),row['name'],Decimal(row['plan']),Decimal(row['motivation']),Decimal(row['motivation_rub']) if 'motivation_rub' in row else None,
            ', '.join(v if v is not None else 'нет' for v in row['coefficients']),', '.join(row['bases']),row['missing']])
    # Names and plan titles are untrusted text, never workbook formulas.
    for page in book:
        for cells in page:
            for cell in cells:
                if isinstance(cell.value,str):cell.data_type='s'
                elif isinstance(cell.value,(int,float,Decimal)):cell.number_format='#,##0.00'
        for column in page.columns:
            page.column_dimensions[column[0].column_letter].width=25
    output=BytesIO();book.save(output);output.seek(0)
    return FileResponse(output,as_attachment=True,filename=f'motivation-staff-2027-{run.pk}.xlsx')
