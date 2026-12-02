from decimal import Decimal
from django import forms
from django.utils import timezone
from zoneinfo import ZoneInfo
from .models import MainCalculationJob, MotivationCalculationSchedule


class MainJobForm(forms.ModelForm):
    class Meta:
        model=MainCalculationJob
        fields=['source_job','scenario','threshold_percent','forecast_usd_rub','mode','enabled','run_at']
        labels={'source_job':'Исходное задание · все кварталы 2026','scenario':'Сценарий','threshold_percent':'Порог перераспределения авторов, %','forecast_usd_rub':'Плановый курс USD/RUB','mode':'Расписание','enabled':'Автозапуск включён','run_at':'Однократный запуск · МСК'}
        widgets={'run_at':forms.DateTimeInput(format='%Y-%m-%dT%H:%M',attrs={'type':'datetime-local'})}

    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.fields['source_job'].queryset=MotivationCalculationSchedule.objects.filter(variant='all_2026',fact_year=2026)
        self.fields['source_job'].required=True
        if self.instance.run_at:self.initial['run_at']=self.instance.run_at.astimezone(ZoneInfo('Europe/Moscow')).replace(tzinfo=None)
        self.fields['threshold_percent'].min_value=0
        self.fields['threshold_percent'].max_value=Decimal('99.9999')

    def clean_run_at(self):
        value=self.cleaned_data.get('run_at')
        if value is not None:
            # Browser datetime-local values are Moscow wall time.
            return value.replace(tzinfo=ZoneInfo('Europe/Moscow'))
        return value

    def clean(self):
        values=super().clean()
        threshold=values.get('threshold_percent')
        if threshold is not None and not 0<=threshold<=Decimal('99.9999'):self.add_error('threshold_percent','Введите от 0 до 99,9999%.')
        rate=values.get('forecast_usd_rub')
        if rate is not None and rate<=0:self.add_error('forecast_usd_rub','Курс должен быть больше нуля.')
        if values.get('enabled') and values.get('mode')=='once':
            at=values.get('run_at')
            if not at or at<=timezone.now():self.add_error('run_at','Укажите будущее время запуска по Москве.')
        return values
