"""Read-only comparison of the matrix's saved unit references and model inputs."""
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode
from django.core.paginator import Paginator
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_GET
from .models import PGGoods, GoodsGroup, GoodsWarningReview
from .services.scenarios import current_scenario
from .services.warning_reviews import warning_details

TEXT = [('planning_group','Товар / плановая группа'),('planning_sales','Группа планов продаж'),
        ('group_goods','Группа товаров'),('brand','Бренд'),('purch','Закупка'),('kind_purch','Вид закупки')]
NUMBERS = [('id','ID'),('volume','Объём · модель, м³/шт.'),('plan_volume','Объём · план, м³/шт.'),
           ('volume_plan_delta','Объём: отклонение от плана, %'),('fact_volume','Объём · факт, м³/шт.'),
           ('volume_fact_delta','Объём: отклонение от факта, %'),('ddp_usd','DDP · модель, USD/шт.'),
           ('plan_ddp_usd','DDP · план, USD/шт.'),('ddp_plan_delta','DDP: отклонение от плана, %'),
           ('fact_ddp_usd','DDP · факт, USD/шт.'),('ddp_fact_delta','DDP: отклонение от факта, %')]
CHECKS = [('any','Любые замечания'),('none','Без замечаний'),('ddp','DDP против плана'),
          ('volume','Объём против плана'),('fact_ddp','DDP против факта'),('fact_volume','Объём против факта'),
          ('missing','Нет плановых данных'),('duty_small','Малая пошлина'),('duty_group','Пошлина против группы')]


def numeric(value):
    if value is None or value == '':return None
    try:
        result=Decimal(str(value).replace(',','.'))
        return result if result.is_finite() else None
    except (InvalidOperation,ValueError):return None


def delta(value,basis):
    value,basis=numeric(value),numeric(basis)
    return (value-basis)/abs(basis)*100 if value is not None and basis else None


@require_GET
def comparison(request):
    scenario,scenarios=current_scenario(request)
    goods=list(PGGoods.objects.filter(scenario_plan=scenario).select_related('kind_purch').order_by('pk')) if scenario else []
    reviews={}
    for review in GoodsWarningReview.objects.filter(good__scenario_plan=scenario).select_related('reviewed_by') if scenario else []:
        reviews.setdefault(review.good_id,{})[review.kind]=review
    duties={group.name_key:group.duty_rate for group in GoodsGroup.objects.all()}
    threshold=numeric(request.GET.get('ddp_threshold',request.session.get('ddp_threshold',10)))
    if threshold is None or threshold < 0:threshold=Decimal(10)
    errors=[]
    columns=[dict(key=key,label=label,numeric=False,value=request.GET.get(key,'')) for key,label in TEXT]
    columns.extend(dict(key=key,label=label,numeric=True,minimum=request.GET.get(key+'_min',''),
        maximum=request.GET.get(key+'_max',''),missing=request.GET.get(key+'_missing')=='1') for key,label in NUMBERS)
    bounds={}
    for column in columns:
        if not column['numeric']:continue
        key=column['key'];low=high=None
        for suffix in ('min','max'):
            raw=request.GET.get(key+'_'+suffix,'').strip()
            value=numeric(raw)
            if raw and value is None:errors.append(f"{column['label']}: некорректная граница.")
            if suffix=='min':low=value
            else:high=value
        if low is not None and high is not None and low>high:errors.append(f"{column['label']}: минимум больше максимума.")
        bounds[key]=(low,high,column['missing'])
    rows=[]
    query=request.GET.copy();query.pop('page',None)
    query['ddp_threshold']=str(threshold)
    comparison_query=query.urlencode()
    options={c['key']:{} for c in columns}
    unfiltered=[]
    for good in goods:
        values={key:str(getattr(good,key) or '') for key,_ in TEXT}
        values.update({key:numeric(getattr(good,key,None)) for key,_ in NUMBERS})
        values.update(volume_plan_delta=delta(good.volume,good.plan_volume),volume_fact_delta=delta(good.volume,good.fact_volume),
            ddp_plan_delta=delta(good.ddp_usd,good.plan_ddp_usd),ddp_fact_delta=delta(good.ddp_usd,good.fact_ddp_usd))
        details=warning_details(good,float(threshold),duties,reviews.get(good.pk))
        for column in columns:
            value=values[column['key']]
            token='__empty__' if value is None or value=='' else str(value)
            label='Нет значения' if token=='__empty__' else (format(value,'f').rstrip('0').rstrip('.') if isinstance(value,Decimal) and '.' in format(value,'f') else str(value))
            options[column['key']][token]=label
        unfiltered.append(dict(good=good,values=values,checks=details))
    for column in columns:
        chosen=set(request.GET.getlist(column['key']+'_in'))
        column['options']=[dict(value=value,label=label,selected=value in chosen) for value,label in sorted(options[column['key']].items(),key=lambda item:item[1].casefold())]
    warning_choices=[dict(value=k,label=v,selected=k in request.GET.getlist('plan_warning')) for k,v in CHECKS]
    status_choices=[dict(value=k,label=v,selected=k in request.GET.getlist('review_status')) for k,v in [('pending','Не проверено'),('reviewed','Проверено')]]
    for item in unfiltered:
        good=item['good'];values=item['values'];details=item['checks']
        if any(column['value'].strip().casefold() not in values[column['key']].casefold() for column in columns if not column['numeric']):continue
        matches=True
        for column in columns:
            selected_values=request.GET.getlist(column['key']+'_in')
            raw=values[column['key']]
            token='__empty__' if raw is None or raw=='' else str(raw)
            if selected_values and token not in selected_values:matches=False
        for key,(low,high,missing) in bounds.items():
            value=values[key]
            if missing and value is not None:matches=False
            if low is not None and (value is None or value<low):matches=False
            if high is not None and (value is None or value>high):matches=False
        if not matches:continue
        statuses=set(request.GET.getlist('review_status')) & {'pending','reviewed'}
        selected=[d for d in details if not statuses or ('reviewed' if d['reviewed'] else 'pending') in statuses]
        if statuses and not selected:continue
        checks=set(request.GET.getlist('plan_warning')) & dict(CHECKS).keys()
        if checks and not (('none' in checks and not details) or ('any' in checks and selected) or any(d['kind'] in checks for d in selected)):continue
        url=reverse('pggoods_list')+'?'+urlencode(dict(scenario=scenario.pk,good=good.pk,
            ddp_threshold=str(threshold),comparison_query=comparison_query))+'#goods-'+str(good.pk)
        rows.append(dict(values=values,good=good,url=url,checks=details,checks_reviewed=bool(details) and all(d['reviewed'] for d in details),cells=[dict(key=c['key'],value=values[c['key']],numeric=c['numeric']) for c in columns]))
    sort=request.GET.get('sort','planning_group')
    if sort not in {c['key'] for c in columns}:sort='planning_group'
    reverse_sort=request.GET.get('dir')=='desc'
    present=[r for r in rows if r['values'][sort] is not None]
    absent=[r for r in rows if r['values'][sort] is None]
    present.sort(key=lambda r:r['values'][sort].casefold() if isinstance(r['values'][sort],str) else r['values'][sort],reverse=reverse_sort)
    rows=[] if errors else present+absent
    page=Paginator(rows,50).get_page(request.GET.get('page'))
    for column in columns:
        sort_query=query.copy();sort_query['sort']=column['key'];sort_query['dir']='desc' if sort==column['key'] and not reverse_sort else 'asc'
        column['sort_url']='?'+sort_query.urlencode()
    return render(request,'model_purch/goods_comparison.html',dict(current_scenario=scenario,all_scenarios=scenarios,
        columns=columns,page_obj=page,query_string=query.urlencode(),errors=errors,threshold=threshold,
        check_choices=warning_choices,status_choices=status_choices,
        total_goods=len(goods),issue_goods=sum(bool(r['checks']) for r in unfiltered),
        thresholds=sorted(set([Decimal(v) for v in (0,5,10,15,20,25,50)]+[threshold]))))
