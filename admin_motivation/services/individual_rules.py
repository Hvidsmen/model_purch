"""Versioned employee participation limits shared by plan, fact and premiums."""
from copy import deepcopy
from datetime import date,timedelta
from uuid import UUID,uuid4
import re
from django.core.exceptions import ValidationError,PermissionDenied
from django.db import transaction

KINDS=('Директора','Кураторы')
TABLE='motivation.PortalIndividualRules'
TEMP='#share_individual_rules'
START='-- __PORTAL_INDIVIDUAL_RULES_BEGIN__'
END='-- __PORTAL_INDIVIDUAL_RULES_END__'
PARTITION_START='/*__PORTAL_INDIVIDUAL_PARTITION_BEGIN__*/'
PARTITION_END='/*__PORTAL_INDIVIDUAL_PARTITION_END__*/'


def validate(rows):
    if not isinstance(rows,list) or len(rows)>1000:raise ValidationError('Допускается до 1000 индивидуальных правил.')
    checked=[];ids=set()
    for row in rows:
        if not isinstance(row,dict):raise ValidationError('Некорректное индивидуальное правило.')
        try:UUID(row['id'])
        except (ValueError,TypeError,KeyError):raise ValidationError('Некорректный идентификатор правила.')
        if row['id'] in ids:raise ValidationError('Повтор идентификатора правила.')
        ids.add(row['id'])
        for field in ('author','subdivision'):
            if not isinstance(row.get(field),str) or not row[field].strip() or len(row[field])>255:raise ValidationError('Укажите сотрудника и подразделение.')
        if row.get('kind') not in KINDS:raise ValidationError('Выберите вид мотивации.')
        try:
            first=date.fromisoformat(row['from']);last=date.fromisoformat(row['to']) if row.get('to') else date.max
        except (TypeError,ValueError,KeyError):raise ValidationError('Укажите корректные даты действия.')
        if last<first:raise ValidationError('Окончание действия раньше начала.')
        for field in ('planning_groups','excluded_channels'):
            values=row.get(field)
            if not isinstance(values,list) or len(values)>500 or any(not isinstance(value,str) or not value.strip() or len(value)>255 for value in values):raise ValidationError('Некорректный список групп или каналов.')
            if len(set(value.strip().casefold() for value in values))!=len(values):raise ValidationError('Повтор значения в правиле.')
        key=tuple(row[field].strip().casefold() for field in ('author','subdivision','kind'))
        if any(other==key and first<=end and begin<=last for other,begin,end in checked):raise ValidationError('Периоды индивидуальных правил одного сотрудника, подразделения и вида мотивации пересекаются.')
        checked.append((key,first,last))
    return rows


@transaction.atomic
def save(actor,version_id,revision,row=None,delete_id=None):
    from base.access import can_access
    from .directors import lock_editable
    if not can_access(actor,'motivation_editor'):raise PermissionDenied
    version=lock_editable(version_id)
    if str(version.revision)!=str(revision):raise ValidationError('Версия изменилась. Обновите страницу.')
    rows=deepcopy(version.individual_rules)
    previous=deepcopy(rows)
    before_revision=version.revision
    if delete_id:
        if not any(item['id']==delete_id for item in rows):raise ValidationError('Правило не найдено.')
        rows=[item for item in rows if item['id']!=delete_id]
    else:
        if row.get('id') and not any(item['id']==row['id'] for item in rows):raise ValidationError('Правило не найдено.')
        row={**row,'id':row.get('id') or str(uuid4())}
        row['author']=row['author'].strip();row['subdivision']=row['subdivision'].strip()
        if row.get('kind')!='Кураторы':
            from .subdivision_aliases import canonical,mapping
            row['subdivision']=canonical(row['subdivision'],mapping())
        rows=[item for item in rows if item['id']!=row['id']]+[row]
    validate(rows)
    version.individual_rules=rows
    version.save(update_fields=['individual_rules'])
    from ..models import touch_version
    touch_version(version.pk);version.refresh_from_db()
    from ..models import CoefficientEditLog
    identity=delete_id or row['id']
    before=next((item for item in previous if item['id']==identity),None)
    after=next((item for item in rows if item['id']==identity),None)
    CoefficientEditLog.objects.create(version=version,actor=actor,actor_label=actor.get_full_name() or actor.username,
        scope_label='Индивидуальные правила мотивации',revision_before=before_revision,revision_after=version.revision,changed_count=1,
        changes=[{'field':'individual_rules','kind':'Индивидуальное правило','goods_label':(after or before)['author'],'before':before,'after':after}])
    return version


def frozen(versions=None):
    from ..models import GlobalCoeffVersion
    versions=list(versions) if versions is not None else list(GlobalCoeffVersion.objects.filter(status='approved').order_by('effective_from','pk'))
    versions=sorted(versions,key=lambda version:(version.effective_from,version.pk))
    result=[]
    for index,version in enumerate(versions):
        next_day=versions[index+1].effective_from if index+1<len(versions) else date.max
        for row in validate(version.individual_rules):
            first=max(version.effective_from,date.fromisoformat(row['from']))
            last=min(next_day,date.fromisoformat(row['to'])+timedelta(days=1) if row.get('to') and row['to']!='9999-12-31' else date.max)
            if first<last:result.append({**deepcopy(row),'version':version.pk,'from':first.isoformat(),'to_exclusive':last.isoformat()})
    return result


def rule_for(version,author,branch,kind,on_date):
    return next((row for row in validate(version.individual_rules) if row['author']==author and row['subdivision']==branch and row['kind']==kind
                 and date.fromisoformat(row['from'])<=on_date and (not row.get('to') or on_date<=date.fromisoformat(row['to']))),None)


def plan_amounts(version,author,branch,kind,line):
    from .motivation_exclusions import amounts_for,normalize,_current,rules
    rule=rule_for(version,author,branch,kind,line.plan_date)
    if rule and rule['planning_groups'] and normalize(line.planning_group_sales,'group') not in {normalize(value,'group') for value in rule['planning_groups']}:
        from decimal import Decimal
        return [Decimal(0)]*5
    extra=[('channel','Директора' if kind=='Кураторы' else kind,normalize(value,'channel')) for value in rule['excluded_channels']] if rule else []
    token=_current.set((*rules(),*extra))
    try:return amounts_for(kind,line.segment_amounts,line.planning_group_sales,line.source_subdivisions)
    finally:_current.reset(token)


def install(cursor,snapshot,table=TEMP):
    """Use parameterized rows; table names are fixed internal constants."""
    if table not in (TEMP,TABLE):raise ValueError('Unknown individual rule table')
    from .motivation_exclusions import normalize
    for name in (table+'Groups',table+'Channels',table):
        target='tempdb..'+name if name.startswith('#') else name
        cursor.execute(f"IF OBJECT_ID(N'{target}',N'U') IS NOT NULL DROP TABLE {name};")
    cursor.execute(f'''CREATE TABLE {table}(Id int NOT NULL,DateFrom date NOT NULL,DateTo date NOT NULL,
 Author nvarchar(255) COLLATE DATABASE_DEFAULT NOT NULL,Subdivision nvarchar(255) COLLATE DATABASE_DEFAULT NOT NULL,
 Kind nvarchar(40) COLLATE DATABASE_DEFAULT NOT NULL);
 CREATE TABLE {table}Groups(RuleId int NOT NULL,Value_ nvarchar(255) COLLATE DATABASE_DEFAULT NOT NULL);
 CREATE TABLE {table}Channels(RuleId int NOT NULL,Value_ nvarchar(255) COLLATE DATABASE_DEFAULT NOT NULL);
 CREATE INDEX IX_IndividualScope ON {table}(Author,Subdivision,Kind,DateFrom,DateTo) INCLUDE(Id);
 CREATE INDEX IX_IndividualGroups ON {table}Groups(RuleId,Value_);
 CREATE INDEX IX_IndividualChannels ON {table}Channels(RuleId,Value_);''')
    for index,row in enumerate(snapshot,1):
        cursor.execute(f'INSERT INTO {table} VALUES(?,?,?,?,?,?)',index,row['from'],row['to_exclusive'],row['author'],row['subdivision'],row['kind'])
        for field,suffix,dimension in (('planning_groups','Groups','group'),('excluded_channels','Channels','channel')):
            for value in row[field]:cursor.execute(f'INSERT INTO {table}{suffix} VALUES(?,?)',index,normalize(value,dimension))


def strip(source):
    source=re.sub(r',\s*'+re.escape(PARTITION_START)+r'[\s\S]*?'+re.escape(PARTITION_END),'',source)
    return re.sub(re.escape(START)+r'[\s\S]*?'+re.escape(END)+'\n?', '',source)


def patch(source,table=TABLE,curator=False):
    """Filter dated employee rows before plan/fact aggregation and gates."""
    if table not in (TEMP,TABLE):raise ValueError('Unknown individual rule table')
    source=strip(source)
    # Output ownership and rule storage are independent: curator SQL writes
    # private #share_* outputs while reading persistent exported rules.
    from .pilot_formula import mask_sql
    code=mask_sql(source)
    candidates=[];points=0
    for private in (False,True):
        locations=[];valid=True
        for target in ('Fact','PlanFact'):
            if private:
                name='#share_fact' if target=='Fact' else '#share_plan_fact'
                pattern=r"\bIF\s+OBJECT_ID\s*\(\s*N?'tempdb\.\."+name+"'"
            else:
                pattern=r"\bIF\s+OBJECT_ID\s*\(\s*N?'(?:DataWH\.)?motivation\."+target+r"(?:All2026|Separate2026)?'"
            matches=[m for m in re.finditer(pattern,source,re.I) if code[m.start():m.start()+2].upper()=='IF']
            points+=len(matches)
            if len(matches)!=1:valid=False
            else:locations.append(matches[0].start())
        if valid and locations[0]<locations[1]:candidates.append(locations)
    if len(candidates)!=1 or points!=2:
        raise ValidationError('Не найдена точка применения индивидуальных правил перед сохранением факта и объединением плана. Обновите SQL-задание расчёта.')
    locations=candidates[0]
    # The native plan can be numbered (e.g. #plan_2024). Match the table
    # built before PlanFact, using the same naming convention as the split.
    plans = set(re.findall(r'\bINTO\s+(#plan(?:_[0-9]+)?)(?![\w#$@])',
                           code[:locations[1]], re.I))
    if len(plans) != 1:
        raise ValidationError('Не удалось однозначно определить временную таблицу плана для индивидуальных правил. Проверьте SQL-задание расчёта.')
    plan_table, = plans
    variable='@PortalIndividualScope'+('Snapshot' if table==TEMP else 'Main')+('Curator' if curator else '')
    from .motivation_exclusions import group_sql
    statements=[]
    for relation,kind in (('#fact','ТипКоэф'),(plan_table,'TypeCoeff_')):
        type_expr=("CASE WHEN p.["+kind+"]=N'Директора' THEN N'Кураторы' ELSE p.["+kind+"] END") if curator else 'p.['+kind+']'
        statements.append(f'''DELETE p FROM {relation} p WHERE EXISTS(SELECT 1 FROM {table} r
 WHERE r.Author=p.[АвторСделки] AND r.Subdivision=p.[Подразделение] AND r.Kind={type_expr}
 AND r.DateFrom<=p.[ДатаЗакрытияСделки] AND p.[ДатаЗакрытияСделки]<r.DateTo
 AND ((EXISTS(SELECT 1 FROM {table}Groups g WHERE g.RuleId=r.Id)
 AND NOT EXISTS(SELECT 1 FROM {table}Groups g WHERE g.RuleId=r.Id AND g.Value_={group_sql('p.[ГруппаПлановПродаж]')}))
 OR EXISTS(SELECT 1 FROM {table}Channels c WHERE c.RuleId=r.Id AND c.Value_=UPPER(LTRIM(RTRIM(COALESCE(p.[Канал],N'')))))));''')
    target='tempdb..'+table if table.startswith('#') else table
    for index in reversed(range(2)):
        at,statement=locations[index],statements[index]
        declare=f'DECLARE {variable} bit=0;\n' if index==0 else ''
        block=START+'\n'+declare+f"IF OBJECT_ID(N'{target}',N'U') IS NOT NULL BEGIN\nIF EXISTS(SELECT 1 FROM {table}) BEGIN\nSET {variable}=1;\n"+statement+'\nEND;\nEND;\n'+END+'\n'
        source=source[:at]+block+source[at:]
    # Director rows replicate the complete branch base per recipient. For
    # individual scopes, each recipient must keep its own execution windows.
    # Policies/sales retain their ordinary shared department gates.
    from .pilot_formula import mask_sql
    code=mask_sql(source)
    pattern=re.compile(r'\bOVER\s*\(\s*PARTITION\s+BY\s*([^()]+)\)',re.I)
    edits=[]
    for match in pattern.finditer(code):
        columns=source[match.start(1):match.end(1)]
        columns_code=code[match.start(1):match.end(1)]
        if re.search(r'АвторСделки|KeyPlan',columns_code,re.I):continue
        type_field=re.search(r'(?:[\w#\[\]]+\.)?\[?ТипКоэф\]?',columns_code,re.I)
        if not type_field:continue
        kind_field=columns[type_field.start():type_field.end()]
        prefix=kind_field.rsplit('.',1)[0]+'.' if '.' in kind_field else ''
        expression=PARTITION_START+f"CASE WHEN {variable}=1 AND {kind_field}=N'Директора' THEN {prefix}[АвторСделки] ELSE N'' END"+PARTITION_END
        edits.append((match.end(1),', '+expression))
    if not edits:raise ValidationError('Не найдены типизированные окна проверки подразделения для индивидуальных правил. Расчёт остановлен.')
    for at,value in reversed(edits):source=source[:at]+value+source[at:]
    return source
