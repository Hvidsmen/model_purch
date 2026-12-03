"""Column facets and typed ordering over already-authorized frozen deal rows."""
from decimal import Decimal
from django.core.exceptions import ValidationError
from .deal_presentation import COLUMNS


def value(row,index):
    raw=row.get(COLUMNS[index][0])
    if raw is None:return ''
    if isinstance(raw,Decimal):return format(raw.normalize(),'f')
    return str(raw)


def label(row,index):
    raw=row.get(COLUMNS[index][0]);kind=COLUMNS[index][2]
    if raw is None:return '—'
    if kind=='date':return raw.strftime('%d.%m.%Y')
    if kind in ('percent','raw_percent'):
        return format((raw*100 if kind=='percent' else raw).normalize(),'f').replace('.',',')+'%'
    return str(raw)


def selections(query):
    return {i:set(query.getlist('col_'+str(i))) for i in range(len(COLUMNS)) if 'col_'+str(i) in query}


def apply(rows,query,*,exclude=None):
    selected=selections(query)
    rows=[r for r in rows if all(i==exclude or value(r,i) in values for i,values in selected.items())]
    sort=query.get('col_sort')
    if sort is not None and exclude is None:
        try:index=int(sort)
        except (ValueError,TypeError):raise ValidationError('Неизвестная колонка сортировки.')
        if index not in range(len(COLUMNS)) or query.get('col_dir','asc') not in ('asc','desc'):
            raise ValidationError('Неизвестная сортировка.')
        key=COLUMNS[index][0]
        known=[r for r in rows if r.get(key) is not None];missing=[r for r in rows if r.get(key) is None]
        known.sort(key=lambda r:r[key].casefold() if isinstance(r[key],str) else r[key],reverse=query.get('col_dir')=='desc')
        rows=known+missing
    return rows


def choices(rows,query):
    try:index=int(query['_column_choices'])
    except (ValueError,TypeError):raise ValidationError('Неизвестная колонка фильтра.')
    if index not in range(len(COLUMNS)):raise ValidationError('Неизвестная колонка фильтра.')
    search=query.get('_column_search','').casefold()[:200]
    options={}
    for row in apply(rows,query,exclude=index):
        text=label(row,index)
        if search in text.casefold():options[value(row,index)]=text
    ordered=sorted(options.items(),key=lambda item:item[1].casefold())
    return dict(options=[dict(value=v,label=l) for v,l in ordered[:100]],more=len(ordered)>100)
