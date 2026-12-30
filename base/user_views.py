from . import motivation_tree, sb_access
from .invitations import invite
from django.urls import reverse
from django.conf import settings
from .project_catalog import selector, assigned_roles, group_in_project
from . import project_access_forms as project_forms
from django import forms
from django.contrib import messages
from django.contrib.auth.models import User, Group
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q, Count
from django.http import JsonResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from django.views.decorators.cache import never_cache
from .directory_email import account_email
from .access import ADMIN, ROLES, role_for, can_access, PROJECT_LABELS
from .admin import PortalRoleFormMixin
from .models import MotivationReportAccess
from .directory_search import search_accounts, DirectoryPending, search_terms


class AccessGroupsField(forms.ModelMultipleChoiceField):
    def label_from_instance(self, obj):
        return sb_access.group_label(obj.name)


class UserForm(PortalRoleFormMixin, forms.ModelForm):
    username = PortalRoleFormMixin.username
    motivation_role = project_forms.project_field('motivation')
    purchases_role = project_forms.project_field('purchases')
    dashboards_role = project_forms.project_field('dashboards')
    split_monitoring_role = project_forms.project_field('split_monitoring')
    sales_planning_role = project_forms.project_field('sales_planning')
    sales_plan_groups = project_forms.planning_scope_field()
    portal_role = PortalRoleFormMixin.portal_role
    report_subdivision = PortalRoleFormMixin.report_subdivision
    report_author = PortalRoleFormMixin.report_author
    password1 = forms.CharField(label='Пароль', required=False, widget=forms.PasswordInput(render_value=False))
    password2 = forms.CharField(label='Повтор пароля', required=False, widget=forms.PasswordInput(render_value=False))
    groups = AccessGroupsField(label='Группы доступа', queryset=Group.objects.exclude(name__in=ROLES).order_by('name'), required=False, widget=forms.CheckboxSelectMultiple)

    class Meta:
        model = User
        fields = ['username', 'first_name', 'last_name', 'email', 'is_active', 'groups']
        labels = {'first_name': 'Имя и отчество', 'last_name': 'Фамилия', 'email': 'Электронная почта', 'is_active': 'Пользователь активен'}

    def __init__(self, *args, actor, **kwargs):
        self.actor = actor
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.fields['username'].disabled = True

    def clean(self):
        data = super().clean()
        if not self.instance.pk and self.data.get('invite_new') == 'yes':
            if not data.get('email'):
                self.add_error('email', 'Для приглашения укажите электронную почту.')
            if not data.get('is_active'):
                self.add_error('is_active', 'Приглашение доступно только для активной учётной записи.')
        password = data.get('password1', '')
        if '\\' in data.get('username', ''):
            if password or data.get('password2'):
                self.add_error('password1', 'Пароль доменного пользователя проверяет Windows. Оставьте поля пустыми.')
        else:
            if not self.instance.pk and not password:
                self.add_error('password1', 'Задайте пароль локального пользователя.')
            if password != data.get('password2', ''):
                self.add_error('password2', 'Пароли не совпадают.')
            if password:
                validate_password(password, self.instance)
        if self.instance.is_superuser and data.get('portal_role') != ADMIN:
            self.add_error('portal_role', 'Суперпользователю необходимо оставить роль администратора.')
        if self.instance.pk == self.actor.pk and (not data.get('is_active') or getattr(self, '_effective_role', data.get('portal_role')) != ADMIN):
            self.add_error(None, 'Нельзя отключить собственную учётную запись или снять свою роль администратора.')
        return data

    @transaction.atomic
    def save(self):
        user = super().save(commit=False)
        if '\\' in user.username:
            # Regenerating an unusable password invalidates active AD sessions.
            if not user.pk or user.has_usable_password():
                user.set_unusable_password()
        elif self.cleaned_data.get('password1'):
            user.set_password(self.cleaned_data['password1'])
        user.is_staff = self._effective_role == ADMIN
        user.save()
        groups = list(self.cleaned_data['groups'])
        if hasattr(self, 'pending_leader_group'):
            groups.append(motivation_tree.ensure_leader_group(*self.pending_leader_group))
        user.groups.set(groups)
        if self.cleaned_data.get('portal_role'):
            user.groups.add(Group.objects.get_or_create(name=self.cleaned_data['portal_role'])[0])
        project_forms.save_assignments(self, user)
        branch, author = self.cleaned_data.get('report_subdivision'), self.cleaned_data.get('report_author', '').strip()
        if branch and author:
            MotivationReportAccess.objects.update_or_create(user=user, defaults={'subdivision': branch, 'deal_author': author})
        else:
            MotivationReportAccess.objects.filter(user=user).delete()
        if hasattr(self, 'directory_entry'):
            person = self.directory_entry.person
            updated = type(person).objects.filter(pk=person.pk, user__isnull=True, is_archived=False).update(user=user)
            if not updated:
                raise Http404('Запись справочника изменилась. Обновите страницу.')
        return user


class UserFilters(forms.Form):
    role = forms.MultipleChoiceField(label='Роли', required=False, choices=[(r, r) for r in ROLES] + [('none', 'Без доступа')], widget=forms.CheckboxSelectMultiple)
    group = forms.MultipleChoiceField(label='Группы', required=False, widget=forms.CheckboxSelectMultiple)

    def __init__(self, *args, project='', **kwargs):
        super().__init__(*args, **kwargs)
        if project:
            from .access import PROJECT_ROLES
            self.fields['role'].choices = [(role, role) for role in PROJECT_ROLES[project]]
        if project == 'motivation':
            self.fields['role'].choices.append((motivation_tree.OFFICE, motivation_tree.OFFICE))
        self.catalog_groups = [group for group in Group.objects.exclude(name__in=ROLES).select_related('portal_scope').prefetch_related('project_access').order_by('name') if group_in_project(group, project)]
        self.fields['group'].choices = [(str(group.pk), sb_access.group_label(group.name)) for group in self.catalog_groups] + [('none', 'Без группы')]


@require_http_methods(['GET', 'POST'])
def users(request):
    preview_sb = getattr(request, 'portal_preview_user', None) and request.GET.get('project') == sb_access.PROJECT
    if preview_sb or not can_access(request.user, 'admin'):
        # A project administrator never reaches the account editor, invitation
        # actions or the catalogs of other projects.
        return sb_access.delegated_users(request)
    project_context = selector(request, 'portal_users')
    project = project_context['selected_project']
    sb_mode = project == sb_access.PROJECT and bool(settings.PLANNING_SB_APPS)
    if sb_mode and request.method == 'POST' and 'sb_section' in request.POST:
        return sb_access.assign(request)
    identifier = request.POST.get('user') if request.method == 'POST' else request.GET.get('edit')
    if identifier and not identifier.isdigit():
        raise Http404
    editing = get_object_or_404(User, pk=identifier) if identifier and identifier.isdigit() else None
    def editor_url(account):
        params = project_context['project_query']
        return reverse('portal_users') + (params + '&' if params else '?') + f'edit={account.pk}#user-editor'

    if request.method == 'POST' and request.POST.get('action') == 'invite':
        if not editing:
            raise Http404
        if request.POST.get('recipient') != editing.email:
            messages.error(request, 'Адрес изменился. Проверьте получателя и повторите отправку.')
        else:
            invite(request, editing)
        if request.POST.get('source') == 'list':
            if request.headers.get('Accept') == 'application/json':
                result = list(messages.get_messages(request))[-1]
                return JsonResponse({'message': str(result), 'level': result.level_tag})
            return redirect(request.get_full_path())
        return redirect(editor_url(editing))
    form = UserForm(request.POST if request.method == 'POST' else None, actor=request.user, instance=editing, initial={'is_active': True} if not editing else None)
    tree_mode = project == 'motivation'
    if tree_mode:
        from admin_motivation.models import Subdivision
        branches = dict(Subdivision.objects.values_list('pk', 'subdivision_key'))
        entries = motivation_tree.directory()
        if not editing or request.GET.get('person'):
            project_context.update(motivation_tree.prepare_editor(request, form, entries, branches))
        if request.GET.get('view') == 'roles':
            project_context['project_query'] += '&view=roles'
    if request.method == 'POST' and form.is_valid():
        saved = form.save()
        messages.success(request, f'Пользователь «{saved.username}» сохранён. Права применятся при следующем открытии страницы сотрудником.')
        if not editing and request.POST.get('invite_new') == 'yes':
            invite(request, saved)
        return redirect(editor_url(saved))
    query = request.GET.get('q', '').strip()[:150]
    catalog = User.objects.select_related('motivation_report_access__subdivision__merged_into').prefetch_related('groups__project_access', 'groups__portal_scope__subdivisions__merged_into', 'project_access').order_by('username')
    if query and not tree_mode:
        for raw, (word, latin) in zip(query.split(), search_terms(query)):
            condition = Q()
            for value in {raw, word, word.capitalize()}:
                condition |= (Q(username__icontains=value) | Q(first_name__icontains=value)
                              | Q(last_name__icontains=value) | Q(email__icontains=value))
            if latin and latin != word:
                condition |= Q(username__icontains=latin) | Q(email__icontains=latin)
            catalog = catalog.filter(condition)
    filters = UserFilters(request.GET, project=project)
    if filters.is_valid():
        roles, groups = filters.cleaned_data['role'], filters.cleaned_data['group']
        if groups and not tree_mode:
            condition = Q(groups__pk__in=[int(value) for value in groups if value != 'none'])
            if 'none' in groups:
                catalog = catalog.annotate(access_groups=Count('groups', filter=Q(groups__pk__in=[group.pk for group in filters.catalog_groups]), distinct=True))
                condition |= Q(access_groups=0)
            catalog = catalog.filter(condition)
    else:
        catalog = catalog.none()
    role_filters = set(filters.cleaned_data.get('role', [])) if filters.is_valid() else set()
    rows = []
    for row in catalog.distinct():
        assignments = assigned_roles(row, full_groups=tree_mode or sb_mode)
        row.catalog_assignments = assignments
        if tree_mode:
            rows.append(row)
            continue
        if project and project not in assignments:
            continue
        effective = {assignments[project]} if project else set(assignments.values())
        if not project and not row.is_active:
            effective = set()
        if role_filters and not (effective & role_filters or ('none' in role_filters and not effective)):
            continue
        rows.append(row)
        if not sb_mode and len(rows) == 200:
            break
    catalog = rows
    branch_ids = {name: pk for pk, name in branches.items()} if tree_mode else {}
    for row in catalog:
        row.portal_role_label = ' · '.join(PROJECT_LABELS[key] + ': ' + role for key, role in row.catalog_assignments.items() if not project or key == project) or 'Без доступа'
        row.catalog_groups = [group for group in row.groups.all() if group.name not in ROLES and group_in_project(group, project)]
        for group in row.catalog_groups:
            group.display_name = sb_access.group_label(group.name)
        row.catalog_branches=[]
        motivation=row.catalog_assignments.get('motivation')
        from .access import REPORT_ROLES, PROJECT_ROLES
        if motivation in REPORT_ROLES:
            scoped=[]
            for group in row.groups.all():
                scope=getattr(group,'portal_scope',None)
                grant=next((grant for grant in group.project_access.all() if grant.project=='motivation'),None)
                eligible=(grant.role if grant else scope.portal_role if scope else '')
                if scope and eligible in PROJECT_ROLES['motivation']:
                    scoped.extend((branch.merged_into or branch).subdivision_key for branch in scope.subdivisions.all())
            personal=getattr(row,'motivation_report_access',None)
            if not scoped and personal and motivation in ('Политик','Продажи'):
                scoped=[(personal.subdivision.merged_into or personal.subdivision).subdivision_key]
            row.catalog_branches=sorted(set(scoped))
        if tree_mode:
            row.tree_branches = [branch_ids[key] for key in row.catalog_branches if key in branch_ids]
    sections = {}
    selected = set(filters.cleaned_data.get('group', [])) if filters.is_valid() else set()
    if tree_mode:
        project_context.update(motivation_tree.tree(request, catalog, entries if filters.is_valid() else {},
                                                     branches, role_filters, selected))
        catalog = [u for u in catalog if project in u.catalog_assignments]
    if sb_mode:
        project_context.update(sb_access.tree(catalog))
    for row in ([] if tree_mode or sb_mode else catalog):
        memberships = row.catalog_groups
        if selected:
            memberships = [group for group in memberships if str(group.pk) in selected]
        destinations = [(f'group-{group.pk}', group.display_name) for group in memberships]
        if not destinations:
            label = row.catalog_assignments.get(project) if project else role_for(row)
            destinations = [('role-' + (label or 'none'), label or 'Без группы')]
        for key, name in destinations:
            section = sections.setdefault(key, {'key': key, 'name': name, 'users': []})
            section['users'].append(row)
    sections = sorted(sections.values(), key=lambda section: (section['name'] == 'Без группы', section['name'].casefold()))
    from .admin_ux import effective_access
    access_summary=effective_access(User.objects.get(pk=editing.pk)) if editing else []
    filters_query = request.GET.copy()
    filters_query.pop('edit', None)
    return render(request, 'base/users.html', {**project_context, 'form': form, 'editing': editing, 'catalog': catalog, 'sections': sections, 'query': query, 'filters': filters, 'filter_query': filters_query.urlencode(), 'access_summary':access_summary})


@never_cache
@require_POST
def directory_email(request):
    if not can_access(request.user, 'admin') or request.portal_preview_user:
        raise PermissionDenied
    username = request.POST.get('username', '').strip()
    if not username or len(username) > 150:
        return JsonResponse({'error': 'Проверьте логин.'}, status=400)
    try:
        return JsonResponse({'email': account_email(username)})
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)
    except RuntimeError:
        return JsonResponse({'error': 'Не удалось прочитать почту из AD. Проверьте доступ к домену.'}, status=503)


@never_cache
@require_GET
def directory(request):
    if not can_access(request.user, 'admin'):
        raise PermissionDenied
    query = request.GET.get('q', '').strip()[:100]
    if len(query) < 3:
        return JsonResponse({'error': 'Введите не менее трёх символов имени или логина.'}, status=400)
    try:
        options = {'background': True}
        if request.GET.get('domain'):
            options['domain'] = request.GET['domain'][:150]
        results = search_accounts(query, **options)
        if not results:
            from .directory_surname import _name_filter
            if _name_filter(query):
                _, latin = next(search_terms(query))
                login_hint = f' и логин «{latin}»' if len(latin) >= 3 else ''
                return JsonResponse({'users': [], 'checked': f'Проверены ФИО «{query}»{login_hint}.'})
            return JsonResponse({'users': []})
        names = Q()
        for row in results:
            names |= Q(username__iexact=row['username'])
        existing = {name.casefold(): pk for name, pk in
                    User.objects.filter(names).values_list('username', 'pk')}
        users = []
        for row in results:
            pk = existing.get(row['username'].casefold())
            users.append({**row, 'portal_id': pk} if pk else row)
        return JsonResponse({'users': users})
    except DirectoryPending as error:
        return JsonResponse({'pending': True, 'message': str(error)}, status=202)
    except RuntimeError as error:
        return JsonResponse({'error': str(error)}, status=503)
    except Exception:
        return JsonResponse({'error': 'Поиск AD недоступен. Проверьте доступ Windows-сервера к домену.'}, status=503)


@require_GET
def directory_domains(request):
    if not can_access(request.user, 'admin'):
        raise PermissionDenied
    from .windows_domains import domain_map
    try:
        domains = domain_map(background=True)
        return JsonResponse({'domains': [{'name': name.upper(), 'dns': dns} for name, dns in sorted(domains.items()) if name]})
    except DirectoryPending as error:
        return JsonResponse({'pending': True, 'message': str(error)}, status=202)
    except Exception:
        return JsonResponse({'error': 'Список доменов AD недоступен. Основной домен можно использовать; для остальных проверьте доступ Windows к доменам и доверительным отношениям.'}, status=503)
