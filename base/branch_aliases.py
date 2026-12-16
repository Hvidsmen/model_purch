"""Presentation aliases. Never update payroll rows, access rules or identity records."""
from collections import defaultdict
from contextvars import ContextVar
from functools import lru_cache
from django.db import connection
from django.contrib.auth.models import User
from django.db.models import Q, Value, CharField, IntegerField, F, OuterRef, Subquery
from threading import Lock
from django.utils.crypto import salted_hmac

observed = ContextVar('branch_display_names', default=None)


def observe(row):
    names = observed.get()
    if names is not None and row.get('Подразделение') == BRANCH:
        for field in ('АвторСделки', 'ScopeAuthor', 'AssignedAuthor', 'Author_'):
            if row.get(field):
                names.add(row[field])


BRANCH = 'Д-Ростов'
LABEL = 'Филиал А'

# Report authors can be fund labels rather than individual employees.
NON_PERSON_AUTHORS = frozenset({'продажи', 'политики', 'директора', 'кураторы', '—', '-', 'без автора'})


def is_person_author(value):
    return bool(value and value.strip() and value.strip().casefold() not in NON_PERSON_AUTHORS)



def code(text):
    return salted_hmac('portal.branch-demo', text.casefold(), algorithm='sha256').hexdigest()[:7].upper()


def row_names(value):
    if isinstance(value, dict):
        for key, child in value.items():
            if key in ('author', 'full_name', 'АвторСделки') and isinstance(child, str):
                yield child
            elif isinstance(child, (list, dict)):
                yield from row_names(child)
    elif isinstance(value, list):
        for child in value:
            yield from row_names(child)


def report_names(labels, run_ids):
    from admin_motivation import models as m
    from admin_motivation.services.shareholder_reports import OPTIONS_KEY
    names = set()
    for model in (m.ShareholderPeriodRead, m.ShareholderPremiumRead, m.ShareholderForecastRead,
                  m.ShareholderPartnerRead, m.ShareholderDealRead, m.ShareholderExecutionRead,
                  m.ShareholderAnnualRead, m.CoefficientReportSummary):
        names.update(model.objects.filter(subdivision__in=labels).order_by().values_list('author', flat=True).distinct())
    for metadata in m.ShareholderCalculation.objects.filter(state='completed').values_list('metadata', flat=True).iterator(chunk_size=8):
        by_author = metadata.get(OPTIONS_KEY, {}).get('author_subdivisions', {})
        names.update(name for name, branches in by_author.items() if set(labels).intersection(branches))
    return frozenset(names)


# Calculation publications are immutable. Rebuild when a run is published or removed.
published_names = lru_cache(maxsize=2)(report_names)


def distribution_names(ids, revisions):
    from admin_motivation import models as m
    people = set()
    for rows, source in m.PremiumDistribution.objects.filter(subdivision_id__in=ids).values_list('rows','source'):
        people.update(row_names(rows))
        people.update(row_names(source))
    for snapshot in m.PremiumDistributionEvent.objects.filter(distribution__subdivision_id__in=ids).values_list('snapshot',flat=True).iterator(chunk_size=8):
        people.update(row_names(snapshot))
    return frozenset(people)


cached_distribution_names = lru_cache(maxsize=2)(distribution_names)


# Serialize cold misses so simultaneous report tabs do not all scan the
# same calculation tables. Current directory membership is read on every request.
_publication_lock = Lock()
_distribution_lock = Lock()


def directory_rows(ids):
    from admin_motivation import models as m
    from .models import MotivationReportAccess

    def rows(query, name, employee_code=None, user=None, author=None):
        return query.order_by().values_list(
            name,
            F(employee_code) if employee_code else Value(None, output_field=CharField()),
            F(user) if user else Value(None, output_field=IntegerField()),
            F(author) if author else Value(None, output_field=CharField()),
        )

    directors = rows(m.DirectorEmployee.objects.filter(subdivisions__in=ids),
                     'full_name', 'employee_code')
    return directors.union(
        rows(m.PoliticianEmployee.objects.filter(subdivisions__in=ids),
             'full_name', 'employee_code', 'user_id', 'deal_author'),
        rows(m.BackOfficeEmployee.objects.filter(subdivision_id__in=ids),
             'full_name', 'personnel_number', 'user_id'),
        rows(m.SalesEmployee.objects.filter(subdivision_id__in=ids),
             'full_name', 'personnel_number', 'user_id'),
        rows(m.CuratorEmployee.objects.filter(subdivisions__in=ids),
             'full_name', 'employee_code', 'user_id'),
        rows(MotivationReportAccess.objects.filter(subdivision_id__in=ids),
             'deal_author', user='user_id'),
        all=True,
    )


def collect():
    from admin_motivation import models as m
    from .models import PortalReportGroup
    branches = list(m.Subdivision.all_objects.filter(
        Q(subdivision_key__iexact=BRANCH) | Q(subdivision_name__iexact=BRANCH)))
    ids = [b.pk for b in branches]
    if not ids:
        return {}
    labels = {BRANCH}
    for b in branches:
        labels.update(filter(None, (b.subdivision_key, b.subdivision_name)))
    aliases = {BRANCH: LABEL, 'Ростов': 'Регион А', 'Ростов-на-Дону': 'Регион А'}
    for name in labels - {BRANCH}:
        aliases.setdefault(name, 'Филиал А-' + code(name))
    people = set()
    links = defaultdict(set)
    short_names = {}
    groups = PortalReportGroup.objects.filter(subdivisions__in=ids)
    for title, uid in groups.values_list('group__name', 'group__user__pk'):
        if uid is not None:
            links[uid]
        if BRANCH.casefold() not in title.casefold() and 'ростов' in title.casefold():
            aliases[title] = 'Группа ' + code(title)
    for full, number, user_id, author in directory_rows(ids):
        names = set(filter(is_person_author, (full, author)))
        people.update(names)
        if user_id:
            links[user_id].update(names)
        if number:
            aliases[str(number)] = 'ID-' + code(str(number))
    runs = tuple(m.ShareholderCalculation.objects.filter(state='completed').order_by('pk').values_list('pk',flat=True))
    if runs:
        loader = report_names if connection.in_atomic_block else published_names
        with _publication_lock:
            people.update(loader(tuple(sorted(labels)), runs))
    latest = m.PremiumDistributionEvent.objects.filter(
        distribution_id=OuterRef('pk')).order_by('-pk').values('pk')[:1]
    revisions = tuple(m.PremiumDistribution.objects.filter(subdivision_id__in=ids)
                      .order_by('pk').values_list('pk', 'revision', Subquery(latest)))
    if revisions:
        loader = distribution_names if connection.in_atomic_block else cached_distribution_names
        with _distribution_lock:
            people.update(loader(tuple(ids), revisions))
    for user in User.objects.filter(pk__in=links).order_by('pk'):
        names = links[user.pk]
        names.discard('')
        preferred = min(names, default='')
        full = (user.last_name + ' ' + user.first_name).strip()
        names.update(filter(None, (full, user.get_full_name())))
        if full and len(full.split()) == 2:
            for longer in people:
                if longer and longer.casefold().startswith(full.casefold() + ' '):
                    names.add(longer)
        tag = code(sorted(names)[0] if names else user.username)
        if '\\' in user.username:
            aliases[user.username.split('\\')[-1]] = 'login-' + tag
        for name in sorted(names, key=lambda x: (x != preferred, x not in people, -len(x), x)):
            aliases[name] = 'Сотрудник ' + tag
        for value, alias in ((user.username, 'user-'+tag), (user.email, tag+'@example.invalid'),
                             (user.last_name, 'Фамилия '+tag)):
            if value:
                aliases.setdefault(value, alias)
        if user.first_name:
            short_names.setdefault(user.first_name, 'Имя '+tag)
    for name in sorted(filter(None, people), key=lambda x: (-len(x), x)):
        name = name.strip()
        if is_person_author(name):
            aliases.setdefault(name, 'Сотрудник ' + code(name))
            parts = name.split()
            if len(parts) >= 3:
                aliases.setdefault(' '.join(parts[:2]), aliases[name])
                aliases.setdefault(f'{parts[0]} {parts[1][0]}.{parts[2][0]}.', aliases[name])
    for name, alias in short_names.items():
        aliases.setdefault(name, alias)
    return aliases
