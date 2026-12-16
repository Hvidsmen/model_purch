"""Director's KPI settings, independent of CEO closing coefficients."""
from decimal import Decimal, InvalidOperation
from django.core.exceptions import ValidationError
from .closing_details import identity


def factor(value):
    try:
        result=Decimal(str(value).replace(',', '.'))
        if not result.is_finite() or not 0<=result<=1 or result!=result.quantize(Decimal('.0001')):
            raise ValueError
        return result
    except (ValueError, TypeError, InvalidOperation):
        raise ValidationError('KPI директора: число от 0 до 1, до четырёх знаков после запятой.')


def settings(rows,kind,kind_value,personal):
    """Blank personal values inherit the kind KPI; zero is an explicit override."""
    people={}
    allowed={identity(row['author']) for row in rows if row['kind']==kind and row.get('author')}
    if set(personal)-allowed:
        raise ValidationError('KPI можно задать только сотруднику текущего вида мотивации.')
    for author,value in personal.items():
        if str(value).strip():people[author]=str(factor(value))
    return {'kind':str(factor(kind_value)),'people':people}


def effective(config,author):
    return factor(config.get('people',{}).get(identity(author),config.get('kind','1')))


def update(batch,user,action,values,comment):
    from collections import defaultdict
    from copy import deepcopy
    from decimal import ROUND_HALF_UP
    from django.utils import timezone
    from .premium_distribution import cash,event,KINDS
    source=deepcopy(batch.source)
    workflow=source['workflow']
    if action=='edit_kpi':
        if 'director_kpi_base' not in source:
            # Old drafts keep their frozen CEO amounts. Never query a newer run.
            rows=deepcopy([row for row in batch.rows if row['kind'] in KINDS])
            for row in rows:row['amount']=row['original']
            for fund in batch.funds:
                total=sum((cash(r['original']) for r in rows if (r['kind'],r['payment'])==(fund['kind'],fund['payment'])),Decimal(0))
                delta=cash(fund['amount'])-total
                if delta:
                    import uuid
                    rows.append(dict(id=uuid.uuid4().hex,kind=fund['kind'],payment=fund['payment'],author='',original=str(delta),amount=str(delta),comment=''))
            source['director_kpi_base']={'funds':deepcopy(batch.funds),'rows':rows}
        workflow['stage']='kpi'
    else:
        if workflow.get('stage')!='kpi' or 'director_kpi_base' not in source:
            raise ValidationError('Сначала откройте этап KPI директора.')
        base=source['director_kpi_base']
        if set(values.get('kinds',{}))-set(KINDS):raise ValidationError('Недоступный вид KPI.')
        if set(values.get('people',{}))-{r['id'] for r in base['rows']}:raise ValidationError('Состав сотрудников KPI изменился.')
        configs={}
        for kind in KINDS:
            people={}
            for row in base['rows']:
                if row['kind']!=kind or not row.get('author'):continue
                key=identity(row['author']);value=values.get('people',{}).get(row['id'],'')
                if not str(value).strip():continue
                value=str(factor(value))
                if key in people and str(people[key])!=str(value):raise ValidationError('Для сотрудника укажите одинаковый KPI во всех выплатах.')
                people[key]=value
            configs[kind]=settings(base['rows'],kind,values.get('kinds',{}).get(kind,'1'),people)

        def calculate(funds,originals):
            rows=deepcopy(originals);totals=defaultdict(lambda:Decimal(0))
            for row in rows:
                original=cash(row['original']);kpi=effective(configs[row['kind']],row['author'])
                # Negative source corrections are not discretionary bonuses.
                amount=(original*kpi).quantize(Decimal('.01'),rounding=ROUND_HALF_UP) if original>=0 else original
                row.update(before_director_kpi=str(original),director_kpi=str(kpi),original=str(amount),amount=str(amount))
                totals[row['kind'],row['payment']]+=amount
            return [{**f,'amount':str(totals[f['kind'],f['payment']])} for f in funds],rows

        batch.funds,batch.rows=calculate(base['funds'],base['rows'])
        currencies={batch.currency:deepcopy(batch.funds)}
        if base.get('other_currency'):
            currencies[base['other_currency']]=calculate(base['other_funds'],base['other_rows'])[0]
        source['funds_by_currency']=currencies
        source['director_kpi']={'settings':configs,'rows':deepcopy(batch.rows),'actor':user.pk,'at':timezone.now().isoformat()}
        workflow['stage']='sales'
        batch.source=source
        from .distribution_stages import initialize
        initialize(batch)
    batch.source=source;batch.revision+=1;batch.save()
    event(batch,user,action,comment)
    return batch


def presentation(snapshot,post=None):
    from .premium_distribution import KINDS,PAYMENTS,cash
    base=snapshot.get('source',{}).get('director_kpi_base',{})
    configs=snapshot.get('source',{}).get('director_kpi',{}).get('settings',{})
    result=[]
    for kind in KINDS:
        config=configs.get(kind,{})
        members=[]
        for row in base.get('rows',[]):
            if row['kind']!=kind:continue
            previous=next((r for r in members if identity(r['author'])==identity(row['author'])),None)
            if previous is not None:
                previous['original']=str(cash(previous['original'])+cash(row['original']))
                if PAYMENTS[row['payment']] not in previous['payment_label']:
                    previous['payment_label']+=', '+PAYMENTS[row['payment']]
                continue
            name='kpi_person_'+row['id']
            members.append({**row,'payment_label':PAYMENTS[row['payment']],'field':name,'value':post.get(name,'') if post is not None else config.get('people',{}).get(identity(row['author']),'')})
        field='kpi_kind_'+kind
        result.append({'kind':kind,'field':field,'value':post.get(field,'1') if post is not None else config.get('kind','1'),'rows':members})
    return result
