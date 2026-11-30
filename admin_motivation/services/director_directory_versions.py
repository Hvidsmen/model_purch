"""Read-only coefficient availability by director and version, independent of rates."""
from collections import defaultdict
from django.db.models import Count
from django.urls import reverse
from ..models import GlobalCoeffVersion,SubdivisionDirectorCoeff
from .versions import effective_version


def enrich(employees,query,branch=None):
    versions=list(GlobalCoeffVersion.objects.order_by('-effective_from','-pk'))
    current=effective_version()
    if query.get('versions_set')=='1':
        selected_ids=set(query.getlist('version'))
    else:
        selected_ids={str(current.pk)} if current else set()
    selected=[v for v in versions if str(v.pk) in selected_ids]
    for version in versions:version.directory_selected=version in selected
    counts=defaultdict(list)
    if employees and selected:
        rows=SubdivisionDirectorCoeff.objects.filter(employee_id__in=[e.pk for e in employees],version_id__in=[v.pk for v in selected])
        if branch:rows=rows.filter(subdivision=branch)
        for row in rows.values('employee_id','version_id','subdivision_id','subdivision__subdivision_key').annotate(count=Count('pk')).order_by('subdivision__subdivision_key'):
            counts[row['employee_id'],row['version_id']].append(dict(
                label=row['subdivision__subdivision_key'],count=row['count'],
                url=reverse('coeff_subdivisions_admin_motivation',args=[row['subdivision_id']])+f"?employee={row['employee_id']}&version={row['version_id']}"))
    for employee in employees:
        employee.coefficient_versions=[dict(version=version,branches=counts[employee.pk,version.pk],count=sum(b['count'] for b in counts[employee.pk,version.pk])) for version in selected]
    return dict(director_versions=versions,selected_director_versions=selected,director_version_colspan=5+len(selected),effective_director_version=current)
