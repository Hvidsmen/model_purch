"""Column facets and typed ordering over already-authorized frozen deal rows."""
from decimal import Decimal
from django.core.exceptions import ValidationError
from .deal_presentation import COLUMNS


def value(row,index,columns=COLUMNS):
    raw=row.get(columns[index][0])
    if raw is None:return ''
    if isinstance(raw,Decimal):return format(raw.normalize(),'f')
    return str(raw)


def label(row,index,columns=COLUMNS):
    raw=row.get(columns[index][0]);kind=columns[index][2]
    if raw is None or raw=='':return '—'
    if kind=='date':return raw.strftime('%d.%m.%Y')
    if kind in ('percent','raw_percent'):
        return format((raw*100 if kind=='percent' else raw).normalize(),'f').replace('.',',')+'%'
    return str(raw)


def selections(query,columns=COLUMNS,prefix='col_'):
    return {i:set(query.getlist(prefix+str(i))) for i in range(len(columns)) if prefix+str(i) in query}


def apply(rows,query,*,exclude=None,columns=COLUMNS,prefix='col_'):
    selected=selections(query,columns,prefix)
    rows=[r for r in rows if all(i==exclude or value(r,i,columns) in values for i,values in selected.items())]
    sort=query.get(prefix+'sort')
    if sort is not None and exclude is None:
        try:index=int(sort)
        except (ValueError,TypeError):raise ValidationError('Неизвестная колонка сортировки.')
        if index not in range(len(columns)) or query.get(prefix+'dir','asc') not in ('asc','desc'):
            raise ValidationError('Неизвестная сортировка.')
        key=columns[index][0]
        known=[r for r in rows if r.get(key) is not None];missing=[r for r in rows if r.get(key) is None]
        known.sort(key=lambda r:r[key].casefold() if isinstance(r[key],str) else r[key],reverse=query.get(prefix+'dir')=='desc')
        rows=known+missing
    return rows


def choices(rows,query,*,columns=COLUMNS,prefix='col_',endpoint='_column_choices'):
    try:index=int(query[endpoint])
    except (ValueError,TypeError):raise ValidationError('Неизвестная колонка фильтра.')
    if index not in range(len(columns)):raise ValidationError('Неизвестная колонка фильтра.')
    search=query.get('_column_search','').casefold()[:200]
    options={}
    for row in apply(rows,query,exclude=index,columns=columns,prefix=prefix):
        text=label(row,index,columns)
        if search in text.casefold():options[value(row,index,columns)]=text
    ordered=sorted(options.items(),key=lambda item:item[1].casefold())
    return dict(options=[dict(value=v,label=l) for v,l in ordered[:100]],more=len(ordered)>100)
