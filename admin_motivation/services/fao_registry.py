"""Document-first FAO queue; the existing branch review remains the accounting boundary."""
from datetime import date
from decimal import Decimal
from django.core import signing
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Prefetch
from ..models import Subdivision,FaoReview,FaoDocument,FaoReviewDocument,FaoCorrection
from . import fao_review
from .fao_documents import summary

SALT='fao-document-choice-v1'
ZERO=Decimal(0)


def source_execution():
    from ..premium_distribution_views import latest_calculation
    from .execution_tracking import latest_for_report
    execution=latest_for_report(latest_calculation('main'),variant='main',persist=True)
    if not execution or execution.state!='completed':
        raise ValidationError('Нужен завершённый основной расчёт для выбора документов ОЗС.')
    return execution


def choices(user,year,quarter,search=''):
    fao_review.authorize(user)
    from ..conns import connect_database
    from .reports_next import current_run
    execution=source_execution()
    pattern='%'+search.strip().replace('~','~~').replace('%','~%').replace('_','~_').replace('[','~[')+'%'
    with current_run(execution):
        connection,cursor=connect_database('vm-dwh','DataWH')
        try:
            connection.timeout=30
            cursor.execute("""SELECT TOP (51) COALESCE(b.SubdivisionName,CONVERT(nvarchar(255),f.[ПодразделениеДокумент])) AS Branch_,
                f.[Номер],CAST(f.[ДатаОтгрузки] AS date) AS DocumentDate_,MIN(CAST(f.[ДатаЗакрытияСделки] AS date)) AS CloseFrom_,MAX(CAST(f.[ДатаЗакрытияСделки] AS date)) AS CloseTo_
              FROM DataWH.motivation.Fact f LEFT JOIN DataWH.dbo.Subdivisions b
                ON CONVERT(nvarchar(255),b.SubdivisionKey)=CONVERT(nvarchar(255),f.[ПодразделениеДокумент])
              WHERE f.[Номер] LIKE ? ESCAPE N'~' AND f.[Номер] NOT LIKE N'ФАО#%'
                AND f.[ДатаОтгрузки] IS NOT NULL AND f.[ДатаЗакрытияСделки] IS NOT NULL
                AND LTRIM(RTRIM(f.[ТипКоэф])) IN (N'Политики',N'Продажи',N'Директора')
              GROUP BY COALESCE(b.SubdivisionName,CONVERT(nvarchar(255),f.[ПодразделениеДокумент])),f.[Номер],CAST(f.[ДатаОтгрузки] AS date)
              ORDER BY DocumentDate_ DESC,f.[Номер],Branch_""",pattern)
            rows=cursor.fetchall()
        finally:connection.close()
    names={b.subdivision_key:b for b in Subdivision.all_objects.all()}
    from ..models import FaoPaymentClosure
    closed=set(FaoPaymentClosure.objects.filter(year=year,period__in=(quarter,5)).values_list('subdivision_id',flat=True))
    result=[]
    for branch_name,number,document_date,closed_from,closed_to in rows[:50]:
        branch=names.get(str(branch_name).strip())
        if not branch or branch.pk in closed:continue
        data=dict(branch=branch.pk,number=str(number).strip(),date=document_date.isoformat(),execution=execution.pk,year=year,quarter=quarter)
        dates=closed_from.strftime('%d.%m.%Y')
        if closed_to!=closed_from:dates+=' — '+closed_to.strftime('%d.%m.%Y')
        result.append(dict(token=signing.dumps(data,salt=SALT),number=str(number),document_date=document_date.strftime('%d.%m.%Y'),ozs_date=dates,branch=branch.subdivision_name))
    return dict(results=result,more=len(rows)>50)


def ensure_document_available(document,year,quarter):
    other=FaoReviewDocument.objects.filter(document=document,review__state='open').exclude(review__year=year,review__quarter=quarter).select_related('review').first()
    if other:
        raise ValidationError(f'Документ уже находится на проверке: {other.review.quarter} квартал {other.review.year}. Сначала завершите эту проверку.')


@transaction.atomic
def add(user,year,quarter,token):
    fao_review.authorize(user)
    try:
        selected=signing.loads(token,salt=SALT,max_age=3600)
        if (selected['year'],selected['quarter'])!=(year,quarter):raise ValueError()
        branch=Subdivision.all_objects.select_for_update().get(pk=selected['branch'])
        document_date=date.fromisoformat(selected['date'])
    except (signing.BadSignature,KeyError,TypeError,ValueError,Subdivision.DoesNotExist):
        raise ValidationError('Выбор документа устарел или изменён. Выберите документ заново.')
    from .period_closure import ensure_open
    ensure_open(branch,year,quarter)
    # Reuse the immutable original snapshot, including after subsequent calculations.
    document=FaoDocument.objects.filter(subdivision=branch,number=selected['number'],document_date=document_date).first()
    if document is None:
        execution=source_execution()
        if execution.pk!=selected['execution']:raise ValidationError('Основной расчёт изменился. Выберите документ заново.')
        from .fao_documents import lookup
        document=lookup(branch,selected['number'],document_date)
    ensure_document_available(document,year,quarter)
    review=fao_review.current(branch,year,quarter)
    if not review or review.state!='open':
        review=fao_review.begin(user,branch,year,quarter,'Проверка РТУ: '+document.number)
    entry,_=FaoReviewDocument.objects.get_or_create(review=review,document=document,defaults={'added_by':user,'actor_label':(user.get_full_name() or user.get_username())[:255]})
    return entry


def document_state(document,review):
    info=summary(document)
    history=getattr(document,'_fao_history',None)
    if history is None:history=list(document.corrections.select_related('review','actor').order_by('pk'))
    effective=[r for r in history if r.review.state=='completed' or r.review_id==review.pk]
    initial=sum((p['amount'] for p in info['premiums']),ZERO)
    amounts={p['kind']:dict(kind=p['kind'],initial=p['amount'],change=ZERO) for p in info['premiums']}
    for item in effective:
        for premium in item.premium_changes:
            amounts.setdefault(premium['kind'],dict(kind=premium['kind'],initial=ZERO,change=ZERO))['change']+=premium['usd']
    for premium in amounts.values():premium['current']=premium['initial']+premium['change']
    change=sum((p['change'] for p in amounts.values()),ZERO)
    latest=effective[-1] if effective else None
    dates=[latest.correction_date.isoformat()] if latest else info['close_dates']
    displayed=[date.fromisoformat(value).strftime('%d.%m.%Y') for value in dates]
    return dict(**info,review=review,current_amount=latest.new_amount if latest else document.original_amount,
        current_dates=dates,current_dates_display=displayed,initial_premium=initial,
        current_premium=initial+change,premium_change=change,premium_rows=list(amounts.values()),history=list(reversed(history)))


def entries(year,quarter):
    links=FaoReviewDocument.objects.filter(review__year=year,review__quarter=quarter).select_related('review','review__subdivision','document','document__subdivision').prefetch_related(Prefetch('document__corrections',queryset=FaoCorrection.objects.select_related('review','actor').order_by('pk'),to_attr='_fao_history')).order_by('-review_id','document__number','pk')
    seen=set();result=[]
    for link in links:
        if link.document_id in seen:continue
        seen.add(link.document_id)
        result.append(dict(entry=link,**document_state(link.document,link.review)))
    return result


@transaction.atomic
def reopen(user,entry_id,revision,year,quarter):
    fao_review.authorize(user)
    entry=FaoReviewDocument.objects.select_related('review','document','review__subdivision').get(pk=entry_id,review__year=year,review__quarter=quarter)
    branch=Subdivision.all_objects.select_for_update().get(pk=entry.review.subdivision_id)
    review=FaoReview.objects.select_for_update().get(pk=entry.review_id)
    ensure_document_available(entry.document,year,quarter)
    current=fao_review.current(branch,year,quarter)
    if review.state!='completed' or review.revision!=revision:
        raise ValidationError('Цикл проверки изменился. Обновите список РТУ.')
    if current.state=='open':
        from .period_closure import ensure_open
        ensure_open(branch,year,quarter)
        FaoReviewDocument.objects.get_or_create(review=current,document=entry.document,defaults={'added_by':user,'actor_label':(user.get_full_name() or user.get_username())[:255]})
        return current
    if current.pk!=review.pk:raise ValidationError('Цикл проверки изменился. Обновите список РТУ.')
    new=fao_review.begin(user,branch,year,quarter,'Повторная проверка РТУ: '+entry.document.number)
    FaoReviewDocument.objects.create(review=new,document=entry.document,added_by=user,actor_label=(user.get_full_name() or user.get_username())[:255])
    return new
