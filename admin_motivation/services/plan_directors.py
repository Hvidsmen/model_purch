"""Persist director identities and coefficients alongside the dated plan snapshot."""
from decimal import Decimal
from ..models import DirectorEmployee
from .director_comparison import DirectorIndex
from .sales_plans import SEGMENTS, number


def global_comparison_bases(plan, versions, *, baseline=None):
    """Rebuild the director-weighted base used by global plan snapshots."""
    from ..models import SubdivisionDirectorCoeff
    from .subdivision_aliases import mapping, canonical
    from .subdivision_scope import excluded_plan_names, included
    from .motivation_exclusions import amounts_for
    aliases = mapping()
    from .active_directors import bindings
    active={(row['employee_id'],row['subdivision']) for row in bindings()}
    staff = {}
    for version, branch, employee in SubdivisionDirectorCoeff.objects.filter(
            version_id__in=[v.pk for v in versions]).order_by().values_list(
                'version_id', 'subdivision__subdivision_key', 'employee_id').distinct().iterator(chunk_size=2000):
        branch=canonical(branch,aliases)
        if (employee,branch) in active:staff.setdefault((version,branch),set()).add(employee)
    employee_names=dict(DirectorEmployee.objects.values_list('pk','full_name')) if any(version.individual_rules for version in versions) else {}
    rows = plan.lines.exclude(subdivision='').exclude(subdivision__in=excluded_plan_names(plan))
    result = {}
    for day, branch, pg, group, brand, segments, sources in rows.order_by().values_list(
            'plan_date', 'subdivision', 'planning_group_sales', 'group', 'brand',
            'segment_amounts', 'source_subdivisions').iterator(chunk_size=2000):
        if not included(branch, aliases):
            continue
        version = baseline or next((v for v in reversed(versions) if v.effective_from <= day), None)
        count = len(staff.get((version.pk, canonical(branch, aliases)), ())) if version else 0
        if not count:
            continue
        amounts = amounts_for('Директора', segments, pg, sources)
        if version and version.individual_rules:
            from types import SimpleNamespace
            from .individual_rules import plan_amounts
            line=SimpleNamespace(plan_date=day,planning_group_sales=pg,segment_amounts=segments,source_subdivisions=sources)
            scoped=[plan_amounts(version,employee_names[staff_id],canonical(branch,aliases),'Директора',line) for staff_id in staff.get((version.pk,canonical(branch,aliases)),())]
            amounts=[sum((values[index] for values in scoped),Decimal(0)) for index in range(5)]
            count=1
        key = (day, pg, group, brand)
        previous = result.get(key, [Decimal(0)] * 5)
        result[key] = [old + value * count for old, value in zip(previous, amounts)]
    return result


class PlanDirectors:
    def __init__(self, versions):
        ids = [version.pk for version in versions]
        self.local = DirectorIndex(ids, local=True)
        self.global_ = DirectorIndex(ids)
        self.names = {row.pk: (row.employee_code, row.full_name) for row in DirectorEmployee.objects.all()}
        from .active_directors import bindings
        self.active={(row['employee_id'],row['subdivision']) for row in bindings()}
        self.global_rows = {}

    def calculate(self, line, version):
        key = (line.plan_date, line.planning_group_sales, line.group, line.brand)
        if not line.subdivision:
            employees = list(self.global_rows.pop(key, {}).values())
            return self.snapshot(employees)
        from .motivation_exclusions import amounts_for
        amounts = amounts_for('Директора',line.segment_amounts,line.planning_group_sales,line.source_subdivisions)
        if not any(amounts):return self.snapshot([])
        from .individual_rules import plan_amounts
        from ..models import GlobalCoeffVersion
        if not hasattr(self,'_individual_versions'):self._individual_versions={}
        if version not in self._individual_versions:self._individual_versions[version]=GlobalCoeffVersion.objects.get(pk=version)
        employees = []
        for staff in sorted(self.local.employees.get((version, line.subdivision), ())):
            if (staff,line.subdivision) not in self.active:continue
            amounts=plan_amounts(self._individual_versions[version],self.names[staff][1],line.subdivision,'Директора',line)
            if not any(amounts):continue
            values, source = self.local.coefficients(version, line.subdivision, staff, *key[1:])
            employee = self.employee(staff, version, values, source)
            employee['subdivisions'] = [line.subdivision]
            employee['segment_amounts'] = list(map(str, amounts))
            employee['motivation'] = str(sum((value * usd for value, usd in zip(values, amounts)), Decimal(0)))
            employees.append(employee)
            if 0 in self.global_.employees.get((version, ''), ()):
                global_values, global_source = self.global_.coefficients(version, '', 0, *key[1:])
            else:
                global_values, global_source = [Decimal(0)] * 5, 'missing'
            global_employee = self.global_rows.setdefault(key, {}).setdefault(staff, self.employee(staff, version, global_values, global_source))
            global_employee['subdivisions'].append(line.subdivision)
            global_employee['segment_amounts'] = [str(Decimal(old) + new) for old, new in zip(global_employee['segment_amounts'], amounts)]
            global_employee['motivation'] = str(Decimal(global_employee['motivation']) + sum((value * usd for value, usd in zip(global_values, amounts)), Decimal(0)))
        return self.snapshot(employees)

    def employee(self, staff, version, values, source):
        code, name = self.names[staff]
        return {'employee_id': staff, 'employee_code': code, 'employee_name': name,
                'version_id': version, 'coefficients': list(map(str, values)), 'source': source,
                'subdivisions': [], 'segment_amounts': ['0'] * 5, 'motivation': '0'}

    @staticmethod
    def snapshot(employees):
        total = sum((Decimal(employee['motivation']) for employee in employees), Decimal(0))
        return total, {'employees': employees, 'motivation': str(total)}
