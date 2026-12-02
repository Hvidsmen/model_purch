"""Frozen 2027 plan-at-100% calculation using the imported employee directories."""
from collections import defaultdict
from datetime import date
from calendar import monthrange
from decimal import Decimal, ROUND_HALF_UP
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Prefetch, F
from ..models import (SalesPlanScenario, GlobalCoeffVersion, Subdivision, SubdivisionCoeff,
    DirectorEmployee, PoliticianEmployee, SalesEmployee, CuratorEmployee,
    SubdivisionDirectorCoeff, CuratorCoefficient, StaffPlanCalculation)
from .sales_plans import SEGMENTS, number, validate_plan_segments
from .director_comparison import DirectorIndex
from .subdivision_scope import with_exclusions, included, excluded_names
from .motivation_exclusions import amounts_for, rules

ZERO = Decimal(0)


def active(person, day):
    end = date(day.year, day.month, monthrange(day.year, day.month)[1])
    start = date(day.year, day.month, 1)
    return ((not getattr(person, 'started_on', None) or person.started_on <= end)
        and (not getattr(person, 'ended_on', None) or person.ended_on >= start))


def shares(amount, count):
    """Equal to a micro-dollar; preserve the exact source total deterministically."""
    base = (amount / count).quantize(Decimal('.000001'), rounding=ROUND_HALF_UP)
    return [base] * (count - 1) + [amount - base * (count - 1)]


@with_exclusions
@transaction.atomic
def calculate(plan_id, version_id, actor, quarter_share=Decimal(80), *, usd_rub):
    usd_rub = number(usd_rub)
    if not 0 < usd_rub <= 1000000:
        raise ValidationError('Укажите курс USD/RUB больше нуля и не более 1 000 000.')
    quarter_share = number(quarter_share)
    if not 0 <= quarter_share <= 100:
        raise ValidationError('Квартальная доля должна быть от 0 до 100%.')
    plan = SalesPlanScenario.objects.select_for_update().get(pk=plan_id, is_deleted=False)
    version = GlobalCoeffVersion.objects.select_for_update().get(pk=version_id)
    lines = list(plan.lines.filter(plan_date__year=2027).exclude(subdivision='').order_by('pk'))
    if not lines:
        raise ValidationError('В выбранном плане нет строк по подразделениям за 2027 год. Загрузите план.')
    branches = list(Subdivision.all_objects.all())
    by_id = {b.pk:b for b in branches}
    by_key = {b.subdivision_key: b for b in branches}
    def calculation_branch(branch):
        return by_id[branch.merged_into_id] if branch.merged_into_id else branch
    by_name = defaultdict(list)
    for b in branches:
        by_name[b.subdivision_name].append(b)
    def resolve(value):
        # The calculation unit is SubdivisionName; source keys are provenance only.
        candidates=by_name[value]
        if len(candidates)==1:return candidates[0]
        matching=[branch for branch in candidates if branch.subdivision_key==value]
        if len(matching)==1:return matching[0]
        # Older imported plans may still carry the portal key in this field.
        if not candidates and value in by_key:return by_key[value]
        raise ValidationError(f'Неоднозначное или неизвестное расчётное подразделение плана (SubdivisionName): {value}.')
    exception_pairs=set(CuratorEmployee.included_excluded_2027.through.objects.filter(
        curatoremployee__is_archived=False,subdivision__curators=F('curatoremployee_id')).values_list('curatoremployee_id','subdivision_id'))
    exception_branches={branch for employee,branch in exception_pairs}
    staff = defaultdict(list)
    warnings = set()
    definitions = [('Политики', PoliticianEmployee), ('Продажи', SalesEmployee),
                   ('Директора', DirectorEmployee), ('Кураторы', CuratorEmployee)]
    output = {}
    for kind, model in definitions:
        people = model.objects.filter(is_archived=False).order_by('pk')
        people = people.select_related('subdivision') if kind == 'Продажи' else people.prefetch_related(Prefetch('subdivisions',queryset=Subdivision.all_objects.all()))
        for person in people:
            assigned = ([person.subdivision] if person.subdivision_id else []) if kind == 'Продажи' else list(
                person.assigned_subdivisions().all() if kind == 'Кураторы' else person.subdivisions.all())
            if not assigned:
                warnings.add(f'{kind} · {person.full_name}: подразделения не назначены, без расчёта.')
            for branch in assigned:
                if not included(branch.subdivision_name) and not (kind == 'Кураторы' and (person.pk,branch.pk) in exception_pairs):
                    continue
                if kind != 'Кураторы':branch=calculation_branch(branch)
                if any(existing.pk==person.pk for existing in staff[kind,branch.pk]):continue
                staff[kind, branch.pk].append(person)
                output[kind, branch.pk, person.pk] = dict(kind=kind, subdivision=branch.subdivision_key,
                    employee_id=person.pk, name=person.full_name, plan=ZERO, quarters=[ZERO]*4,
                    annual=ZERO, total=ZERO, status='Нет плана', missing=False)
    # All fallbacks remain inside the explicitly chosen version and branch.
    cells = {}; group_min = {}; table_min = {}
    rates = SubdivisionCoeff.objects.filter(version=version).select_related('subdivision','goods','type_coeff','segment')
    from .subdivision_aliases import coefficient_rows as merged_rows
    inputs=[]
    for rate in rates:
        kind = rate.type_coeff.type_coeff_name
        segment = rate.segment.segment_name.upper().replace('K','O',1)
        if kind not in ('Политики','Продажи') or segment not in SEGMENTS:
            continue
        goods = rate.goods
        inputs.append((kind,rate.subdivision.subdivision_key,goods.planning_group_sales,goods.group,goods.brand,segment,number(rate.motivation_coeff)))
    for kind,branch_key,pg,group,brand,segment,value in merged_rows(inputs,1,range(6)):
        branch_id=by_key[branch_key].pk
        key = (kind,branch_id,pg,group,brand,segment)
        if key in cells:
            raise ValidationError('Неоднозначные коэффициенты для одной классификации.')
        if not -1 <= value <= 1:
            raise ValidationError('Коэффициент вне диапазона от -1 до 1.')
        cells[key] = value
        group_key = (kind,branch_id,pg)
        table_key = (kind,branch_id)
        group_min[group_key] = min(group_min.get(group_key,value),value)
        table_min[table_key] = min(table_min.get(table_key,value),value)
    indices = {kind: DirectorIndex([version.pk],local=True,coefficient_model=model,merge_aliases=kind!='Кураторы')
               for kind,model in [('Директора',SubdivisionDirectorCoeff),('Кураторы',CuratorCoefficient)]}
    details = []
    for line in lines:
        validate_plan_segments(line.amount_usd,[number(line.segment_amounts.get(s,0)) for s in SEGMENTS])
        # Preserve physical branches for curators; do not repeat a merged total.
        parts = line.source_subdivisions or {resolve(line.subdivision).subdivision_key: {
            'amount':str(line.amount_usd),'segments':line.segment_amounts}}
        if abs(sum((number(p['amount']) for p in parts.values()),ZERO)-line.amount_usd) > Decimal('.0001'):
            raise ValidationError('Исходные подразделения не сходятся с суммой строки плана.')
        for source, part in parts.items():
            known=by_key.get(source)
            # Keep only intentional physical scopes: merged curator branches and
            # explicitly configured excluded branches (e.g. Катюша / Прочее).
            if known and (known.merged_into_id or known.pk in exception_branches or not included(known.subdivision_name)):
                physical=known
            else:
                name=part.get('subdivision_name') or (known.subdivision_name if known else line.subdivision)
                physical=resolve(name)
            is_excluded=not included(physical.subdivision_name)
            if is_excluded and physical.pk not in exception_branches:
                continue
            segments = part['segments']; amount = number(part['amount'])
            validate_plan_segments(amount,[number(segments.get(s,0)) for s in SEGMENTS])
            source_parts = {source:part}
            for kind,_ in definitions:
                if is_excluded and kind != 'Кураторы':
                    continue
                branch=physical if kind=='Кураторы' else calculation_branch(physical)
                people = [p for p in staff[kind,branch.pk] if active(p,line.plan_date)]
                if not people:
                    if amount and kind != 'Кураторы' and staff[kind,branch.pk]:
                        warnings.add(f'{kind} · {branch.subdivision_key}: нет действующих сотрудников для строки {line.pk}.')
                    continue
                bases = amounts_for(kind,segments,line.planning_group_sales,source_parts)
                plan_shares = shares(amount,len(people)) if kind in ('Политики','Продажи') else [amount]*len(people)
                if kind in ('Политики','Продажи'):
                    values = []
                    for segment in SEGMENTS:
                        value = cells.get((kind,branch.pk,line.planning_group_sales,line.group,line.brand,segment))
                        if value is None:
                            value = group_min.get((kind,branch.pk,line.planning_group_sales),table_min.get((kind,branch.pk)))
                        values.append(value)
                    missing = any(v is None and basis for v,basis in zip(values,bases))
                    fund = sum(((v or ZERO)*basis for v,basis in zip(values,bases)),ZERO)
                    rewards = shares(fund,len(people))
                for i,person in enumerate(people):
                    if kind in indices:
                        index = indices[kind]
                        values, origin = index.coefficients(version.pk,branch.subdivision_key,person.pk,
                            line.planning_group_sales,line.group,line.brand)
                        missing = origin == 'missing' and any(bases)
                        reward = sum((v*b for v,b in zip(values,bases)),ZERO)
                    else:
                        reward = rewards[i]
                    row = output[kind,branch.pk,person.pk]
                    row['plan'] += plan_shares[i]
                    row['quarters'][(line.plan_date.month-1)//3] += reward*quarter_share/100
                    row['annual'] += reward*(100-quarter_share)/100
                    row['total'] += reward
                    row['missing'] |= bool(missing)
                    row['status'] = 'Нет коэффициентов — сумма неполная' if row['missing'] else 'Рассчитано при 100%'
                    if missing:
                        warnings.add(f'{kind} · {calculation_branch(branch).subdivision_key} · {person.full_name}: нет коэффициентов, строка {line.pk}.')
                    details.append(dict(line_id=line.pk,date=str(line.plan_date),kind=kind,
                        subdivision=branch.subdivision_key,source_subdivision=physical.subdivision_key,employee_id=person.pk,name=person.full_name,
                        plan=str(plan_shares[i]),motivation=str(reward),
                        coefficients=[str(v) if v is not None else None for v in values],
                        bases=list(map(str,bases)),missing=bool(missing)))
    rows = sorted(output.values(),key=lambda r:(r['kind'],r['subdivision'],r['name'],r['employee_id']))
    for row in rows:
        row['display_subdivision']=calculation_branch(by_key[row['subdivision']]).subdivision_key
        if row['kind']=='Кураторы' and row['status']=='Нет плана' and any(
                row['employee_id']==person and by_key[row['subdivision']].pk==branch for person,branch in exception_pairs):
            warnings.add(f"Кураторы · {row['subdivision']} · {row['name']}: в выбранном загруженном плане «{plan.title}» нет строк за 2027 год для этого назначения. Проверьте загрузку и соответствие подразделений источнику плана.")
        for field in ('plan','annual','total'):
            row[field] = str(row[field])
        row['quarters_rub'] = [str(v*usd_rub) for v in row['quarters']]
        row['annual_rub'] = str(number(row['annual'])*usd_rub)
        row['total_rub'] = str(number(row['total'])*usd_rub)
        row['quarters'] = list(map(str,row['quarters']))
    for detail in details:
        detail['motivation_rub'] = str(number(detail['motivation'])*usd_rub)
    totals_by_kind={kind:str(sum((number(row['total']) for row in rows if row['kind']==kind),ZERO)) for kind,_ in definitions}
    result = dict(totals_by_kind=totals_by_kind,total_rub=str(sum((number(r['total_rub']) for r in rows),ZERO)),rows=rows,details=details,warnings=sorted(warnings),
        total=str(sum((number(r['total']) for r in rows),ZERO)))
    return StaffPlanCalculation.objects.create(created_by=actor,plan=plan,version=version,
        inputs=dict(usd_rub=str(usd_rub),year=2027,basis='plan_at_100',plan_title=plan.title,source_version=plan.source_version,plan_loaded_at=plan.loaded_at.isoformat() if plan.loaded_at else None,
            version_title=str(version),version_status=version.status,version_revision=version.revision,
            quarter_share=str(quarter_share),year_share=str(100-quarter_share),
            curator_exceptions_2027=[list(pair) for pair in sorted(exception_pairs)],
            excluded_subdivisions=list(excluded_names()),participation_rules=list(rules())),result=result)
