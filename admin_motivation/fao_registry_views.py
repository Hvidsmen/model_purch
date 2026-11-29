"""Quarter → document chooser → RTU queue and correction dialog."""
import logging
from calendar import monthrange
from datetime import date
from urllib.parse import urlencode
from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import JsonResponse,Http404
from django.shortcuts import get_object_or_404,redirect,render
from django.urls import reverse
from django.utils import timezone
from .models import FaoReview,FaoReviewDocument,FaoPaymentClosure
from .fao_views import Adjustment
from .services import fao_registry as registry,fao_review as service


class Period(forms.Form):
    year=forms.IntegerField(min_value=2000,max_value=2100,label='Год')
    quarter=forms.TypedChoiceField(coerce=int,choices=[(q,f'{q} квартал') for q in range(1,5)],label='Квартал проверки')

    def clean(self):
        data=super().clean();today=timezone.localdate()
        if data.get('year') and data.get('quarter') and (data['year'],data['quarter'])>(today.year,(today.month-1)//3+1):
            raise ValidationError('Будущие кварталы недоступны для проверки ФАО.')
        return data


def page(request):
    service.authorize(request.user)
    data=request.POST if request.method=='POST' else request.GET
    today=timezone.localdate()
    selection=Period(data if 'year' in data or 'quarter' in data else None,initial={'year':today.year,'quarter':(today.month-1)//3+1})
    rows=[];opened=None;adjustment=None;preview=None;reviews=[]
    valid=selection.is_valid()
    if request.method=='GET' and data.get('action')=='documents':
        if not valid:return JsonResponse({'error':'Выберите доступные год и квартал.'},status=400)
        search=data.get('q','').strip()
        if len(search)>255:return JsonResponse({'error':'Номер документа слишком длинный.'},status=400)
        try:return JsonResponse(registry.choices(request.user,**selection.cleaned_data,search=search))
        except ValidationError as exc:return JsonResponse({'error':' '.join(exc.messages)},status=400)
        except Exception:
            logging.getLogger(__name__).exception('FAO document choice failed')
            return JsonResponse({'error':'Не удалось получить документы исходного расчёта. Повторите поиск.'},status=503)
    if valid:
        year,quarter=selection.cleaned_data['year'],selection.cleaned_data['quarter']
        target=reverse('motivation_fao_review')+'?'+urlencode(dict(year=year,quarter=quarter))
        selected_document=data.get('document')
        if request.method=='POST':
            action=data.get('action')
            try:
                if action=='add':
                    entry=registry.add(request.user,year,quarter,data.get('choice',''))
                    messages.success(request,'РТУ добавлена в список проверки.')
                    return redirect(target)
                elif action in ('preview','adjust'):
                    entry=get_object_or_404(FaoReviewDocument,document_id=data.get('document'),review_id=data.get('review'),review__year=year,review__quarter=quarter)
                    adjustment=Adjustment(data)
                    if adjustment.is_valid():
                        values=adjustment.cleaned_data
                        review=entry.review
                        if review.revision!=values['revision']:raise ValidationError('Проверка изменена. Обновите страницу.')
                        args=(request.user,review,entry.document,values.get('new_amount'),values['correction_date'],values['excluded'])
                        if action=='preview':preview=service.preview(*args)
                        else:
                            service.adjust(request.user,review.pk,values['revision'],entry.document_id,values.get('new_amount'),values['correction_date'],values['excluded'])
                            messages.success(request,'Новая дата ОЗС и сумма сохранены. Изменение премии учтётся этой датой после завершения проверки и пересчёта.')
                            return redirect(target)
                elif action in ('finish','recalculate'):
                    review=get_object_or_404(FaoReview,pk=data.get('review'),year=year,quarter=quarter)
                    if action=='finish':
                        review=service.finish(request.user,review.pk,int(data.get('revision','0')))
                        messages.success(request,'Проверка завершена. После пересчёта потребуется повторное подтверждение коэффициентов и распределение.')
                    try:
                        service.recalculate(request.user,review)
                        messages.success(request,'Пересчёт запущен.')
                    except Exception as exc:
                        logging.getLogger(__name__).exception('FAO calculation start failed')
                        messages.error(request,'Проверка сохранена. '+(' '.join(exc.messages) if isinstance(exc,ValidationError) else 'Пересчёт не запущен; повторите запуск.'))
                    return redirect(target)
                elif action=='reopen':
                    registry.reopen(request.user,int(data.get('entry','0')),int(data.get('revision','0')),year,quarter)
                    messages.success(request,'Открыт новый цикл корректировки. История и исходные премии сохранены.')
                    return redirect(target)
                else:raise ValidationError('Неизвестное действие.')
            except Http404:raise
            except (ValidationError,ValueError,TypeError) as exc:
                messages.error(request,' '.join(exc.messages) if isinstance(exc,ValidationError) else 'Проверьте документ и версию проверки.')
            except Exception:
                logging.getLogger(__name__).exception('FAO registry mutation failed')
                messages.error(request,'Операция не выполнена. Повторите после проверки исходного расчёта.')
        rows=registry.entries(year,quarter)
        closed={c.subdivision_id:c for c in FaoPaymentClosure.objects.filter(year=year,period__in=(quarter,5)).order_by('-period')}
        for row in rows:
            row['payment_closure']=closed.get(row['document'].subdivision_id)
            row['url']=target+'&document='+str(row['document'].pk)
        if selected_document:
            opened=next((r for r in rows if str(r['document'].pk)==str(selected_document)),None)
            if opened is None:raise Http404('РТУ не добавлена в проверку выбранного квартала.')
            if adjustment is None:
                month=(quarter-1)*3+1
                first=date(year,month,1);last=date(year,month+2,monthrange(year,month+2)[1])
                initial_date=min(max(today,first),last)
                if opened['current_dates']:
                    try:initial_date=min(max(date.fromisoformat(opened['current_dates'][0]),first),last)
                    except ValueError:pass
                adjustment=Adjustment(initial=dict(review=opened['review'].pk,revision=opened['review'].revision,document=opened['document'].pk,new_amount=opened['current_amount'],correction_date=initial_date))
            adjustment.fields['correction_date'].label='Новая дата ОЗС'
            adjustment.fields['correction_date'].widget.attrs.update(min=date(year,quarter*3-2,1).isoformat(),max=date(year,quarter*3,monthrange(year,quarter*3)[1]).isoformat())
        reviews=list(FaoReview.objects.filter(year=year,quarter=quarter).select_related('subdivision').order_by('subdivision__subdivision_name','-pk'))
        seen=set();latest=[]
        for review in reviews:
            if review.subdivision_id in seen:continue
            seen.add(review.subdivision_id)
            latest.append(dict(review=review,payment_closure=closed.get(review.subdivision_id)))
        reviews=latest
    else:target=reverse('motivation_fao_review')
    return render(request,'admin_motivation/fao_registry.html',dict(selection=selection,period_valid=valid,queue=rows,opened=opened,adjustment=adjustment,preview=preview,review_states=reviews,target=target,skip_motivation_workflow=True))
