"""Import names and branch links into the chosen directory; never infer roles."""
from io import BytesIO
from zipfile import ZipFile, BadZipFile
from xml.etree.ElementTree import ParseError
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from openpyxl import load_workbook, Workbook
from openpyxl.utils.exceptions import InvalidFileException
from ..models import BackOfficeEmployee, DirectorEmployee, SalesEmployee, PoliticianEmployee, Subdivision, EmployeeDirectoryImportLock

KINDS = {
    'directors': ('Директора', DirectorEmployee, 'motivation_director_directory'),
    'politicians': ('Политики', PoliticianEmployee, 'motivation_politicians'),
    'backoffice': ('Бэк-офис', BackOfficeEmployee, 'motivation_backoffice_employees'),
    'sales': ('Продажи', SalesEmployee, 'motivation_sales_employees'),
}
HEADERS = {'фио', 'ф.и.о.', 'фамилия', 'фамилии', 'сотрудник', 'фамилия имя отчество'}
BRANCH_HEADERS = {'филиал','филиалы','подразделение','подразделения'}


def name_key(value):
    return ' '.join(value.split()).casefold()


def template():
    book = Workbook();book.active.title = 'Сотрудники';book.active.append(['ФИО','Подразделение'])
    book.active.column_dimensions['A'].width = 45;book.active.column_dimensions['B'].width = 28
    output = BytesIO();book.save(output);book.close()
    return output.getvalue()


def read_rows(upload):
    if not upload or not upload.name.lower().endswith('.xlsx'):
        raise ValidationError('Выберите файл Excel .xlsx с колонками «ФИО» и «Подразделение».')
    if upload.size > 5 * 1024 * 1024:
        raise ValidationError('Максимальный размер файла — 5 МБ.')
    raw = upload.read()
    try:
        with ZipFile(BytesIO(raw)) as archive:
            if sum(item.file_size for item in archive.infolist()) > 30 * 1024 * 1024:
                raise ValidationError('Файл Excel слишком большой после распаковки.')
        book = load_workbook(BytesIO(raw), read_only=True, data_only=False)
    except (BadZipFile, ValueError, KeyError, OSError, ParseError, InvalidFileException):
        raise ValidationError('Не удалось прочитать файл Excel.')
    try:
        rows = []
        for number, row in enumerate(book.active.iter_rows(), 1):
            if number > 10000:
                raise ValidationError('Максимум 10 000 строк на активном листе файла.')
            if any(cell.value is not None and str(cell.value).strip() for cell in row):rows.append((number,row))
        header = next(((i,j) for i,(_,row) in enumerate(rows[:50]) for j,cell in enumerate(row)
                       if isinstance(cell.value,str) and name_key(cell.value) in HEADERS),None)
        branch_column = None
        if header is not None:
            start,column=header
            branch_column=next((j for j,cell in enumerate(rows[start][1]) if isinstance(cell.value,str) and name_key(cell.value) in BRANCH_HEADERS),None)
            rows=rows[start+1:]
        else:
            columns={j for _,row in rows for j,cell in enumerate(row) if cell.value is not None and str(cell.value).strip()}
            if len(columns)!=1:
                raise ValidationError('Нужны заголовки «ФИО» и «Подразделение». Без заголовка допускается один столбец с именами.')
            column=columns.pop()
        prepared,seen,duplicates=[],set(),0
        for number,row in rows:
            if column>=len(row) or row[column].value is None or not str(row[column].value).strip():continue
            cell=row[column]
            if cell.data_type=='f' or not isinstance(cell.value,str):
                raise ValidationError(f'Строка {number}: ФИО должно быть текстом, без формул.')
            name=' '.join(cell.value.split())
            branch=''
            if branch_column is not None and branch_column<len(row) and row[branch_column].value is not None:
                branch_cell=row[branch_column]
                if branch_cell.data_type=='f' or not isinstance(branch_cell.value,str):
                    raise ValidationError(f'Строка {number}: подразделение должно быть текстом, без формул.')
                branch=' '.join(branch_cell.value.split())
            if len(name)>255 or len(branch)>255:
                raise ValidationError(f'Строка {number}: ФИО или подразделение длиннее 255 символов.')
            key=name_key(name),name_key(branch)
            if key in seen:duplicates+=1;continue
            seen.add(key);prepared.append(dict(name=name,branch=branch))
            if len(prepared)>2000:raise ValidationError('Можно загрузить не больше 2000 связок ФИО — подразделение.')
        if not prepared:raise ValidationError('В файле нет имён для загрузки.')
        return prepared,duplicates
    except (ValueError,KeyError,OSError,ParseError,InvalidFileException):
        raise ValidationError('Не удалось прочитать строки Excel.')
    finally:book.close()


def _build(kind, records, *, write=False):
    model=KINDS[kind][1]
    single_branch = kind in ('sales', 'backoffice')
    people={}
    archived={}
    queryset=model.objects.all().order_by('pk')
    if not single_branch:queryset=queryset.prefetch_related('subdivisions')
    assigned={}
    for person in queryset:
        if person.is_archived:
            archived.setdefault(name_key(person.full_name),[]).append(person)
            continue
        people.setdefault(name_key(person.full_name),[]).append(person)
        if not single_branch:assigned[id(person)]={b.pk for b in person.subdivisions.all()}
    branches={}
    branch_keys={}
    for branch in Subdivision.objects.all():
        branch_keys[name_key(branch.subdivision_key)]={branch.pk:branch}
        for label in (branch.subdivision_key,branch.subdivision_name):
            if label:branches.setdefault(name_key(label),{})[branch.pk]=branch
    result=[]
    for record in records:
        key=name_key(record['name']);label=record.get('branch','')
        row=dict(name=record['name'],source_branch=label,branch=None,action='exists',error='',archived=False)
        candidates=list(branch_keys.get(name_key(label),branches.get(name_key(label),{})).values()) if label else []
        if label and len(candidates)!=1:
            row['error']='Подразделение не найдено или название неоднозначно. Исправьте код/название в Excel.'
            result.append(row);continue
        branch=candidates[0] if candidates else None
        row['branch']=str(branch) if branch else ''
        matches=people.get(key,[])
        if single_branch:
            exact=[p for p in matches if p.subdivision_id==branch.pk] if branch else matches
            unassigned=[p for p in matches if p.subdivision_id is None and not p.is_archived]
            if branch and not exact and len(unassigned)>1:
                row['error']='Найдено несколько сотрудников без филиала. Уточните справочник перед импортом.'
                result.append(row);continue
            person=exact[0] if exact else unassigned[0] if branch and unassigned else None
        else:
            if len(matches)>1 and branch:
                row['error']='Найдено несколько действующих сотрудников с этим ФИО. Уточните справочник перед привязкой филиала.'
                result.append(row);continue
            person=matches[0] if matches else None
        if single_branch and branch and person is not None and person.subdivision_id!=branch.pk and any(p.subdivision_id==branch.pk for p in archived.get(key,[])):
            row['error']='В этом филиале уже есть архивная запись сотрудника с этим ФИО. Уточните её перед переносом действующего сотрудника.'
            result.append(row);continue
        if person is None:
            # Archive is not a matching candidate. Preserve an archive-only
            # record rather than reactivate it or collide with a sales key.
            archived_matches=archived.get(key,[])
            if single_branch and branch:
                archived_matches=[p for p in archived_matches if p.subdivision_id==branch.pk]
            if archived_matches:
                row['archived']=True;result.append(row);continue
        if person is None:
            values=dict(full_name=record['name'])
            if single_branch:values['subdivision']=branch
            person=model.objects.create(**values) if write else model(**values)
            people.setdefault(key,[]).append(person)
            if not single_branch:assigned[id(person)]=set()
            row['action']='create'
        if branch:
            if single_branch:
                if person.subdivision_id!=branch.pk:
                    person.subdivision=branch
                    if write:person.save(update_fields=['subdivision'])
                    row['action']='assign'
            elif branch.pk not in assigned[id(person)]:
                if write:person.subdivisions.add(branch)
                assigned[id(person)].add(branch.pk)
                if row['action']!='create':row['action']='assign'
        row['person_id']=person.pk
        result.append(row)
    if write and any(row['error'] for row in result):
        raise ValidationError('Импорт не выполнен: устраните ошибки сопоставления ФИО и подразделений. Все изменения отменены.')
    return result


def preview(kind,records):
    return _build(kind,records)


def apply(batch):
    EmployeeDirectoryImportLock.objects.get_or_create(kind=batch.kind)
    with transaction.atomic():
        EmployeeDirectoryImportLock.objects.select_for_update().get(kind=batch.kind)
        batch=type(batch).objects.select_for_update().get(pk=batch.pk)
        if batch.applied_at:return batch.result
        rows=_build(batch.kind,batch.rows,write=True)
        batch.result=dict(added=sum(r['action']=='create' for r in rows),assigned=sum(r['action']=='assign' for r in rows),existing=sum(r['action']=='exists' for r in rows))
        batch.applied_at=timezone.now()
        batch.save(update_fields=['result','applied_at'])
        return batch.result
