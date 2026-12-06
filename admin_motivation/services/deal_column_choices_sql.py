"""Small scalar DISTINCT projection for a column menu, never full deal payloads."""
from datetime import date
from decimal import Decimal
import json
from django.core.exceptions import ValidationError
from django.db import connection
from django.db.models import F,Func,TextField
from django.db.models.fields.json import KeyTextTransform
from django.db.models.functions import Collate
from .deal_presentation import COLUMNS
from .deal_column_filters import selections,choices
from .report_read_models import FIELDS


class JSONScalar(Func):
    output_field=TextField()

    def __init__(self,key):
        self.key=key
        super().__init__(F('payload'))

    def as_sql(self,compiler,db,**extra):
        if db.vendor not in ('sqlite','microsoft'):
            return compiler.compile(KeyTextTransform(self.key,self.source_expressions[0]))
        column,params=compiler.compile(self.source_expressions[0])
        function='JSON_EXTRACT' if db.vendor=='sqlite' else 'JSON_VALUE'
        return function+'('+column+',%s)',[*params,'$.'+json.dumps(self.key,ensure_ascii=False)]


def column_choices(run,query,values):
    from .shareholder_deals import scoped_rows
    from .shareholder_reports import KINDS
    from .shareholder_scope import permits
    try:index=int(query['_column_choices'])
    except (ValueError,TypeError):raise ValidationError('Неизвестная колонка фильтра.')
    if index not in range(len(COLUMNS)):raise ValidationError('Неизвестная колонка фильтра.')
    kind=query.get('type')
    if kind not in KINDS or not query.get('subdivision'):
        raise ValidationError('Выберите тип коэффициента и подразделение.')
    # Only the target, active other column filters and permission identities.
    selected=selections(query)
    needed={index,*[i for i in selected if i!=index],0,2}
    typed={field:key for key,field in FIELDS.items()}
    expressions={}
    for i in sorted(needed):
        field=COLUMNS[i][0]
        if field=='ДатаЗакрытияСделки':expression=F('closed_date')
        elif field in typed:expression=F(typed[field])
        else:expression=JSONScalar(field)
        if connection.vendor=='microsoft' and COLUMNS[i][2]!='date':
            expression=Collate(expression,'Latin1_General_100_BIN2')
        expressions['column_'+str(i)]=expression
    source=scoped_rows(run,kind,query,start=values['StartDate'],end=values['EndDate'])
    source=source.annotate(**expressions).order_by().values(*expressions).distinct()
    def records():
        for item in source.iterator(chunk_size=500):
            row={}
            for i in needed:
                raw=item['column_'+str(i)]
                if raw is not None:
                    if COLUMNS[i][2]=='date' and raw!='':raw=date.fromisoformat(str(raw)[:10])
                    elif COLUMNS[i][2] in ('money','percent','raw_percent'):raw=Decimal(str(raw))
                row[COLUMNS[i][0]]=raw
            if permits(row,'deals_'+KINDS[kind],kind=kind,run=run):yield row
    return choices(records(),query)
