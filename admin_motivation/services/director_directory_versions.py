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
    for version in selected:
        value=query.get(f'presence_{version.pk}', '')
        version.directory_presence=value if value in ('yes','no') else ''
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
    active_filters=[v for v in selected if v.directory_presence]
    filtered=[employee for employee in employees if all(
        bool(counts[employee.pk,version.pk]) == (version.directory_presence == 'yes')
        for version in active_filters)]
    return dict(director_filtered_employees=filtered,director_presence_filtered=bool(active_filters),director_versions=versions,selected_director_versions=selected,director_version_colspan=5+len(selected),effective_director_version=current)
