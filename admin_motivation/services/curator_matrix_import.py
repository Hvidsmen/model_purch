"""Import only the named curator sheet; never create people, assignments or products."""
from collections import defaultdict
from decimal import Decimal,InvalidOperation,ROUND_HALF_UP
from hashlib import sha256
from io import BytesIO
import json,re,unicodedata
from zipfile import ZipFile,BadZipFile
from django.core.exceptions import ValidationError
from django.db import transaction
from openpyxl import load_workbook,Workbook
from ..models import CuratorEmployee,CuratorCoefficient,CoefficientEditLog,GlobalCoeffVersion
from .coefficient_matrix_scope import goods as matrix_goods
from .directors import lock_editable

SHEET='Коэффициенты ув проф умен быт'
KEYS=tuple('k'+str(i) for i in range(5))
HEADERS=('Куратор','Подразделение','Группа планов продаж','Группа ERP','Марка / бренд','K0','K1','K2','K3','K4')


def norm(value):return re.sub(r'\s+','',unicodedata.normalize('NFKC',str(value or '')).casefold().replace('ё','е'))


def rate(value):
    try:
        percent=isinstance(value,str) and value.strip().endswith('%')
        text=str(value).strip().replace('\xa0','').replace(' ','').replace(',','.')
        result=Decimal(text[:-1] if percent else text)/(100 if percent else 1)
        if not result.is_finite() or not -1<=result<=1:raise ValueError()
        return str(result)
    except (InvalidOperation,ValueError,TypeError):raise ValidationError('Ставки K0–K4 должны быть числами от −100% до 100%. Формулы и пустые отдельные ступени не принимаются.')


def blocks_above(rows, head):
    """Each K0–K4 group belongs only to the roster above its own five columns."""
    from openpyxl.utils import get_column_letter
    if head+1 >= len(rows):
        raise ValidationError('Нужен заголовок ступеней K0–K4.')
    steps = [norm(value).replace('к','k') for value in rows[head+1]]
    starts = [i for i in range(4,len(steps)) if steps[i]=='k0']
    if not starts:
        raise ValidationError('Нужен заголовок ступеней K0–K4.')
    blocks=[];seen=set()
    for start in starts:
        label=get_column_letter(start+1)+'–'+get_column_letter(start+5)
        if steps[start:start+5] != ['k0','k1','k2','k3','k4']:
            raise ValidationError(f'Блок {label}: нужны все заголовки K0–K4 по порядку.')
        if norm(rows[head][start]) in ('политики','продажи','директора'):
            raise ValidationError(f'Блок {label}: это ставки другого вида мотивации. Выберите файл коэффициентов кураторов.')
        names=[]
        for row in rows[:head]:
            for value in row[start:start+5]:
                if value is None or not str(value).strip():continue
                if not isinstance(value,str) or value.startswith('='):
                    raise ValidationError(f'Блок {label}: над ставками должен быть текстовый список кураторов.')
                for name in value.splitlines():
                    name=name.strip()
                    if not name or norm(name) in ('кураторы','коэффициентыкураторов'):continue
                    if norm(name) in seen:
                        raise ValidationError(f'Куратор «{name}» указан повторно в списках блоков.')
                    seen.add(norm(name));names.append(name)
        has_rates=any(any(value is not None and str(value).strip() for value in row[start:start+5]) for row in rows[head+2:])
        if not names and not has_rates:continue
        if not names:
            raise ValidationError(f'Блок {label}: над ставками нет списка кураторов.')
        if not has_rates:
            raise ValidationError(f'Блок {label}: для перечисленных кураторов не заполнены товарные ставки.')
        blocks.append(dict(start=start,names=names,label=label))
    return blocks


def parse(upload):
    content=upload.read(5*1024*1024+1)
    if len(content)>5*1024*1024:raise ValidationError('Файл должен быть не больше 5 МБ.')
    try:
        with ZipFile(BytesIO(content)) as archive:
            if sum(i.file_size for i in archive.infolist())>32*1024*1024:raise ValidationError('Слишком большой распакованный Excel.')
        book=load_workbook(BytesIO(content),read_only=True,data_only=False)
    except (BadZipFile,KeyError,ValueError):raise ValidationError('Не удалось прочитать XLSX.')
    try:
        if SHEET not in book.sheetnames:raise ValidationError('В файле нет листа «'+SHEET+'». Другие листы не загружаются.')
        sheet=book[SHEET]
        if sheet.max_row>20000 or sheet.max_column>100:raise ValidationError('Слишком большая матрица. Не более 20000 строк и 100 колонок.')
        rows=list(sheet.iter_rows(max_col=max(10,sheet.max_column),values_only=True))
        flat=tuple(str(v or '').strip() for v in rows[0][:10])==HEADERS if rows else False
        names=[];items=[];block_count=0
        if flat:
            for line,row in enumerate(rows[1:],2):
                if not any(v is not None and str(v).strip() for v in row):continue
                name=str(row[0] or '').strip()
                if not name:raise ValidationError(f'Строка {line}: не указан куратор.')
                if name not in names:names.append(name)
                values=row[5:10]
                if any(v is not None for v in values) and not all(v is not None for v in values):raise ValidationError(f'Строка {line}: заполните все K0–K4.')
                items.append(dict(name=name,branch=str(row[1] or '').strip(),goods=[str(v or '').strip() for v in row[2:5]],rates=[rate(v) for v in values] if any(v is not None for v in values) else None,line=line))
        else:
            headers=[i for i,r in enumerate(rows) if norm(r[1])==norm('Группа планов продаж') and norm(r[2])==norm('Группа ERP') and norm(r[3])==norm('Марка / бренд')]
            if len(headers)!=1:raise ValidationError('Не найдена единственная таблица «Группа планов продаж / Группа ERP / Марка / бренд».')
            head=headers[0]
            blocks=blocks_above(rows,head);block_count=len(blocks)
            names=[name for block in blocks for name in block['names']]
            for i,row in enumerate(rows[head+2:],head+3):
                if not any(v is not None and str(v).strip() for v in row):continue
                if not all(v is not None and str(v).strip() for v in row[1:4]):raise ValidationError(f'Строка {i}: заполните товарную матрицу.')
                for block in blocks:
                    values=row[block['start']:block['start']+5]
                    filled=[value is not None and str(value).strip()!='' for value in values]
                    if not any(filled):continue
                    if not all(filled):raise ValidationError(f"Строка {i}, блок {block['label']}: заполните все K0–K4.")
                    items.append(dict(goods=[str(v).strip() for v in row[1:4]],rates=[rate(v) for v in values],names=block['names'],line=i))
        if not names or not items:raise ValidationError('На листе должны быть список кураторов и товарные ставки.')
        return dict(names=names,items=items,flat=flat,block_count=block_count)
    finally:book.close()


def roster():
    employees=list(CuratorEmployee.objects.filter(is_archived=False).order_by('pk'))
    through=CuratorEmployee.subdivisions.through
    assignments=list(through.objects.filter(curatoremployee__is_archived=False).select_related('subdivision').order_by('curatoremployee_id','subdivision_id'))
    branches=defaultdict(list)
    for item in assignments:branches[item.curatoremployee_id].append(item.subdivision)
    digest=sha256(json.dumps([(e.pk,e.full_name,[(b.pk,b.subdivision_key,b.subdivision_name) for b in branches[e.pk]]) for e in employees],ensure_ascii=False).encode()).hexdigest()
    return employees,branches,digest


def resolve(version,parsed):
    employees,branches,digest=roster();by_name=defaultdict(list)
    for e in employees:by_name[norm(e.full_name)].append(e)
    file_names={norm(n):n for n in parsed['names']}
    unknown=[name for name in parsed['names'] if len(by_name[norm(name)])!=1]
    missing=[e.full_name for e in employees if norm(e.full_name) not in file_names]
    unassigned=[e.full_name for e in employees if norm(e.full_name) in file_names and not branches[e.pk]]
    goods=defaultdict(list)
    for good in matrix_goods(version):goods[tuple(norm(v) for v in (good.planning_group_sales,good.group,good.brand))].append(good)
    errors=[];prepared=[];seen=set();rounded=0
    for source in parsed['items']:
        matches=goods[tuple(norm(v) for v in source['goods'])]
        if len(matches)!=1:errors.append(f"Строка {source['line']}: товар не найден однозначно в глобальной матрице выбранной версии: {' / '.join(source['goods'])}.");continue
        for name in ([source['name']] if parsed['flat'] else source.get('names',parsed['names'])):
            people=by_name[norm(name)]
            if len(people)!=1:continue
            employee=people[0];targets=branches[employee.pk]
            if parsed['flat']:
                targets=[b for b in targets if norm(source['branch']) in (norm(b.subdivision_key),norm(b.subdivision_name))]
                if len(targets)!=1:errors.append(f"Строка {source['line']}: филиал не найден среди назначений куратора {name}.");continue
            for branch in targets:
                key=(employee.pk,branch.pk,matches[0].pk)
                if key in seen:errors.append(f"Строка {source['line']}: повтор матрицы {name} / {branch} / {matches[0]}.");continue
                seen.add(key)
                if source['rates'] is None:continue
                values=[Decimal(v).quantize(Decimal('.000001'),rounding=ROUND_HALF_UP) for v in source['rates']]
                rounded+=any(Decimal(v)!=q for v,q in zip(source['rates'],values))
                prepared.append(dict(employee=employee.pk,name=employee.full_name,branch=branch.pk,branch_label=branch.subdivision_key,goods=matches[0].pk,goods_label=str(matches[0]),rates=[str(v) for v in values],display_rates=[format(v*100,'.4f').replace('.',',')+'%' for v in values]))
    return dict(unknown=unknown,missing=missing,unassigned=unassigned,errors=list(dict.fromkeys(errors))[:100],rows=prepared,roster=digest,rounded=rounded,
        ready=bool(prepared) and not (unknown or missing or unassigned or errors),people=len(employees),matrices=len(prepared),blocks=parsed.get('block_count',0))


@transaction.atomic
def apply(user,version_id,revision,parsed,fingerprint):
    from base.access import can_access
    from django.core.exceptions import PermissionDenied
    if not can_access(user,'motivation_editor'):raise PermissionDenied
    version=lock_editable(version_id)
    list(CuratorEmployee.objects.select_for_update().filter(is_archived=False))
    if str(version.revision)!=str(revision):raise ValidationError('Версия изменилась. Повторите загрузку и проверку.')
    plan=resolve(version,parsed)
    if plan['roster']!=fingerprint:raise ValidationError('Состав кураторов или их филиалы изменились. Повторите проверку файла.')
    if not plan['ready']:raise ValidationError('Не пройдены проверки состава кураторов, назначений или матрицы. Данные не изменены.')
    created=[];updated=[];changes=[];existing={(r.employee_id,r.subdivision_id,r.goods_id):r for r in CuratorCoefficient.objects.filter(version=version)}
    for item in plan['rows']:
        row=existing.get((item['employee'],item['branch'],item['goods']))
        adding=row is None
        if adding:row=CuratorCoefficient(version=version,employee_id=item['employee'],subdivision_id=item['branch'],goods_id=item['goods'])
        changed=False
        for key,value in zip(KEYS,item['rates']):
            before=None if adding else getattr(row,key);after=Decimal(value)
            if before!=after:
                changes.append(dict(model='CuratorCoefficient',goods_id=item['goods'],employee_id=item['employee'],subdivision_id=item['branch'],field=key,before=str(before) if before is not None else None,after=str(after)))
                setattr(row,key,after);changed=True
        if adding:created.append(row)
        elif changed:updated.append(row)
    if created:CuratorCoefficient.objects.bulk_create(created,batch_size=200)
    if updated:CuratorCoefficient.objects.bulk_update(updated,KEYS,batch_size=200)
    version.refresh_from_db()
    if changes:CoefficientEditLog.objects.create(version=version,actor=user,actor_label=user.get_full_name() or user.get_username(),scope_label='Импорт коэффициентов кураторов: '+SHEET,revision_before=int(revision),revision_after=version.revision,changed_count=len(changes),changes=changes)
    return dict(created=len(created),updated=len(updated))


def workbook(version):
    employees,branches,_=roster();goods=list(matrix_goods(version))
    existing={(r.employee_id,r.subdivision_id,r.goods_id):r for r in CuratorCoefficient.objects.filter(version=version)}
    book=Workbook();sheet=book.active;sheet.title=SHEET;sheet.append(HEADERS)
    for employee in employees:
        if not branches[employee.pk]:sheet.append([employee.full_name]);continue
        for branch in branches[employee.pk]:
            for good in goods:
                row=existing.get((employee.pk,branch.pk,good.pk))
                sheet.append([employee.full_name,branch.subdivision_key,good.planning_group_sales,good.group,good.brand,*[getattr(row,key) if row else None for key in KEYS]])
    from openpyxl.styles import Font,PatternFill,Alignment
    from openpyxl.utils import get_column_letter
    for row in sheet:
        for cell in row:
            if isinstance(cell.value,str):cell.data_type='s'
            cell.font=Font(name='Calibri',size=11,bold=cell.row==1,color='263650')
            cell.alignment=Alignment(vertical='center',wrap_text=True)
            if cell.row==1:cell.fill=PatternFill('solid',fgColor='EEE9FA')
            elif cell.column>=6:cell.number_format='0.0000%'
    for i,width in enumerate((36,25,26,38,24,15,15,15,15,15),1):sheet.column_dimensions[get_column_letter(i)].width=width
    sheet.freeze_panes='F2';sheet.auto_filter.ref=sheet.dimensions
    if not GlobalCoeffVersion.objects.filter(pk=version.pk,revision=version.revision).exists():
        book.close();raise ValidationError('Версия изменилась во время выгрузки. Повторите скачивание.')
    output=BytesIO();book.save(output);book.close();output.seek(0);return output
