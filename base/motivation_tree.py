"""Directory and account projections for the motivation user editor."""
from collections import defaultdict
from dataclasses import dataclass

from django.contrib.auth.models import Group, User
from django.http import Http404

from admin_motivation import models as m
from .access import (BRANCH_DIRECTOR, DEPUTY_DIRECTOR, POLITICIAN, SALES, CURATOR,
                     ROLES)
from .models import GroupProjectAccess, PortalReportGroup
from .project_catalog import group_roles
from .directory_search import search_terms

OFFICE = 'Бэк-офис'
LEADERS = (BRANCH_DIRECTOR, DEPUTY_DIRECTOR)
ORDER = (*LEADERS, POLITICIAN, SALES, OFFICE, CURATOR)
SOURCES = {
    'director': (m.DirectorEmployee, BRANCH_DIRECTOR),
    'politician': (m.PoliticianEmployee, POLITICIAN),
    'sales': (m.SalesEmployee, SALES),
    'office': (m.BackOfficeEmployee, OFFICE),
    'curator': (m.CuratorEmployee, CURATOR),
}


def normalized(value):
    return ' '.join(value.casefold().replace('ё', 'е').split())


@dataclass
class Entry:
    role: str
    person: object
    source: str
    branches: list

    @property
    def user_id(self):
        return getattr(self.person, 'user_id', None)


def directory():
    result = {}
    for source, (model, role) in SOURCES.items():
        records = model.objects.filter(is_archived=False)
        if role in (SALES, OFFICE):
            records = records.select_related('subdivision__merged_into')
        else:
            records = records.prefetch_related('subdivisions')
        for person in records:
            if role in (SALES, OFFICE):
                branch = person.subdivision
                branches = [branch.merged_into_id or branch.pk] if branch else []
            else:
                branches = [branch.pk for branch in person.subdivisions.all()]
            deputy = role == BRANCH_DIRECTOR and 'зам' in person.position.casefold().split('директор')[0]
            result[f'{source}-{person.pk}'] = Entry(
                DEPUTY_DIRECTOR if deputy else role, person, source, branches or [0])
    return result


def leader_groups(branch, role):
    """Only groups scoped to this branch with no additional privileges."""
    scopes = PortalReportGroup.objects.filter(subdivisions=branch).select_related(
        'group', 'group__portal_scope').prefetch_related(
        'subdivisions', 'group__project_access', 'group__permissions').order_by('group_id')
    return [s.group for s in scopes if s.group.name not in ROLES
            and s.portal_role in ('', role) and group_roles(s.group) == {'motivation': role}
            and len(s.subdivisions.all()) == 1 and not s.group.permissions.all()]


def ensure_leader_group(branch, role):
    # Called inside UserForm.save's transaction. Serialize concurrent additions.
    subdivision = m.Subdivision.objects.select_for_update().filter(pk=branch).first()
    if not subdivision:
        raise Http404('Подразделение изменилось. Обновите страницу.')
    choices = leader_groups(branch, role)
    if choices:
        return choices[0]
    # An existing group with the same name may cover other branches or projects.
    # Never repurpose it or grant its privileges based on a name match.
    limit = Group._meta.get_field('name').max_length
    number = 1
    while True:
        suffix = ' · ' + role + (f' ({number})' if number > 1 else '')
        name = subdivision.subdivision_key[:limit - len(suffix)] + suffix
        group, created = Group.objects.get_or_create(name=name)
        if created:
            break
        number += 1
    scope = PortalReportGroup.objects.create(group=group, portal_role='')
    scope.subdivisions.add(subdivision)
    GroupProjectAccess.objects.create(group=group, project='motivation', role=role)
    return group


def prepare_editor(request, form, entries, branches):
    params = request.GET
    token = params.get('person')
    entry = entries.get(token)
    if token and (not entry or entry.user_id):
        raise Http404
    if not entry and 'add_role' not in params:
        return {}
    role = entry.role if entry else params.get('add_role')
    branch = params.get('branch', '0')
    if (role not in ORDER or not branch.isdecimal() or len(branch) > 10
            or int(branch) not in {0, *branches} or (entry and int(branch) not in [pk if pk in branches else 0 for pk in entry.branches])):
        raise Http404
    branch = int(branch)
    if form.instance.pk:
        if not entry or str(form.instance.pk) != params.get('edit'):
            raise Http404
        if entry.source != 'director' and type(entry.person).objects.filter(user=form.instance).exists():
            raise Http404('У этой учётной записи уже есть привязка.')
    if role != OFFICE:
        form.initial['motivation_role'] = role
    if branch:
        form.initial['report_subdivision'] = branch
    if entry and role in (SALES, POLITICIAN):
        form.initial['report_author'] = getattr(entry.person, 'deal_author', '') or entry.person.full_name
    if role in LEADERS and branch and not form.instance.pk:
        form.tree_leader = (branch, role)
        choices = leader_groups(branch, role)
        if choices:
            form.initial['groups'] = [choices[0].pk]
    options = None
    if entry and entry.source != 'director':
        form.directory_entry = entry
        if not form.instance.pk:
            used = type(entry.person).objects.exclude(user_id=None).values('user_id')
            options = User.objects.exclude(pk__in=used).exclude(pk=request.user.pk).order_by('last_name', 'username')
    return dict(tree_accounts=options, tree_token=token, tree_branch_id=branch, tree_entry=entry, tree_role=role, tree_branch=branches.get(branch),
                auto_group=hasattr(form, 'tree_leader'),
                needs_group=role in LEADERS and not branch)


def tree(request, accounts, entries, branches, roles, selected):
    by_role = request.GET.get('view') == 'roles'
    query = normalized(request.GET.get('q', '')[:150])
    terms = list(search_terms(query))
    params = request.GET.copy()
    for key in ('edit', 'person', 'branch', 'add_role'):
        params.pop(key, None)
    def link(**values):
        data = params.copy()
        for key, value in values.items():
            data[key] = value
        return '?' + data.urlencode()

    sections = defaultdict(lambda: defaultdict(list))
    visible = set()
    users = {u.pk: u for u in accounts}
    matches = defaultdict(set)
    shown = set()

    def add(branch, role, user=None, token='', name=''):
        if roles and role not in roles:
            return
        if selected:
            groups = {str(g.pk) for g in user.catalog_groups} if user else set()
            if not selected.intersection(groups or {'none'}):
                return
        title = branches.get(branch, 'Без подразделения' if role in ORDER else 'Центральный офис')
        label = name or user.get_full_name() or user.username
        search = [title, role, label]
        if user:
            search.extend((user.username, user.email, user.get_full_name(), user.last_name+' '+user.first_name))
        text = normalized(' '.join(search))
        login = normalized(user.username + ' ' + user.email) if user else ''
        if query and not all(word in text or (latin and latin in login) for word, latin in terms):
            return
        identity = user.pk if user else token
        visible.add(identity)
        key = (title, role, identity)
        if key in shown:
            return
        shown.add(key)
        url = link(edit=user.pk) if user else link(person=token, branch=branch)
        active = (str(user.pk) == request.GET.get('edit') if user else token == request.GET.get('person'))
        sections[title][role].append(dict(active=active, name=label, role=role, user=user, url=url+'#user-editor',
                                          branch=title, branch_id=branch, identity=identity))

    # A name match only consolidates the display. It never grants or saves access.
    for u in accounts:
        role = u.catalog_assignments.get('motivation')
        if not role:
            continue
        names = [u.last_name+' '+u.first_name]
        access = getattr(u, 'motivation_report_access', None)
        if access and role in (POLITICIAN, SALES):
            names.append(access.deal_author)
        for branch in u.tree_branches:
            for name in names:
                if name.strip():
                    matches[branch, role, normalized(name)].add(u.pk)

    linked = set()
    for token, entry in entries.items():
        for branch in entry.branches:
            u = users.get(entry.user_id)
            if not entry.user_id:
                candidates = matches[branch, entry.role, normalized(entry.person.full_name)]
                if len(candidates) == 1:
                    u = users[next(iter(candidates))]
            if u and u.catalog_assignments.get('motivation') == entry.role:
                linked.add((u.pk, branch))
            add(branch if branch in branches else 0, entry.role, u, token, entry.person.full_name)
    linked_ids = {pk for pk, _ in linked}
    for u in accounts:
        role = u.catalog_assignments.get('motivation')
        if role:
            for branch in u.tree_branches or [0]:
                if (u.pk, branch) not in linked and (branch or u.pk not in linked_ids):
                    add(branch, role, u)

    if not (query or roles or selected or by_role):
        for title in branches.values():
            sections[title]
    ids = {title: pk for pk, title in branches.items()}
    def role_key(role):
        return ORDER.index(role) if role in ORDER else len(ORDER)
    def block(role, items, branch=None):
        return dict(name=role, active=any(i["active"] for i in items), items=sorted(items, key=lambda x: normalized(x['name'])),
                    url=link(add_role=role, branch=branch)+'#user-editor'
                    if branch and role in ORDER and role not in (CURATOR, OFFICE) else None)
    nodes = []
    if by_role:
        buckets = defaultdict(dict)
        for groups in sections.values():
            for role, items in groups.items():
                for item in items:
                    previous = buckets[role].setdefault(item['identity'], item)
                    if previous is not item:
                        previous['branch'] += ', ' + item['branch']
        nodes = [block(role, list(buckets[role].values())) for role in sorted(buckets, key=role_key)]
    else:
        for title in sorted(sections, key=lambda t: (t == 'Без подразделения', t != 'Центральный офис', t)):
            groups = sections[title]
            branch = ids.get(title)
            if branch and not (query or roles or selected):
                for role in ORDER:
                    if role != CURATOR:
                        groups[role]
            nodes.append(dict(name=title, active=any(i["active"] for rows in groups.values() for i in rows), count=len({i['identity'] for rows in groups.values() for i in rows}),
                              blocks=[block(role, groups[role], branch) for role in sorted(groups, key=role_key)]))
    return dict(tree_nodes=nodes, by_role=by_role, tree_count=len(visible),
                tree_open=bool(query or roles or selected), branch_url=link(view='branches'),
                role_url=link(view='roles'))
