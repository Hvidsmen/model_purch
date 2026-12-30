from unittest import skipUnless
from unittest.mock import patch

from django.conf import settings
from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.auth.models import Group, User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from .access import ADMIN, ANALYST
from .models import GroupProjectAccess, UserProjectAccess
from .preview import SESSION_KEY
from .sb_registry import Section


@skipUnless(settings.PLANNING_SB_APPS, 'Install Planning first')
class DelegatedSBAccessTests(TestCase):
    project = 'split_monitoring'

    def setUp(self):
        self.actor = User.objects.create_user('sb-manager')
        self.grant = UserProjectAccess.objects.create(user=self.actor, project=self.project, role=ADMIN)
        self.employee = User.objects.create_user('sb-employee', email='private@example.com')
        self.client.force_login(self.actor)
        self.index = reverse('split_monitoring_index')
        self.users = reverse('portal_users')
        self.tree = self.users + '?project=split_monitoring'
        self.data = dict(sb_section='vrf', sb_account=self.employee.pk, sb_level='viewers')

    def test_project_admin_has_only_the_section_tree(self):
        home = self.client.get(self.index)
        self.assertContains(home, 'Права доступа')
        self.assertContains(home, f'href="{self.tree}"')
        UserProjectAccess.objects.create(user=self.employee, project=self.project, role=ANALYST)
        private = Group.objects.create(name='Private dashboard group')
        self.employee.groups.add(private, Group.objects.get(name='vrf_editors'))
        page = self.client.get(self.tree)
        self.assertContains(page, 'id="sb-vrf"')
        self.assertContains(page, 'name="sb_account"')
        self.assertContains(page, self.employee.username)
        for forbidden in ('id="portal-user-form"', 'id="user-editor"', 'Все проекты', 'project=motivation',
                          'Отправить приглашение', 'Посмотреть как сотрудник', 'edit=', self.employee.email,
                          private.name, reverse('portal_user_groups'), reverse('portal_directory_search')):
            self.assertNotContains(page, forbidden)

    def test_grant_change_and_revoke_leave_other_rights_intact(self):
        other = Group.objects.create(name='Other membership')
        self.employee.groups.add(other)
        UserProjectAccess.objects.create(user=self.employee, project='dashboards', role=ANALYST)
        for level, group in [('viewers', 'sb_vrf_viewers'), ('editors', 'vrf_editors'), ('remove', None)]:
            data = dict(self.data, sb_level=level)
            if level == 'remove':
                data['previous'] = 'editors'
            response = self.client.post(self.tree, data)
            self.assertEqual(response.status_code, 302)
            self.assertEqual(self.client.get(response.url).status_code, 200)
            self.assertCountEqual(self.employee.groups.values_list('name', flat=True),
                                  [other.name, group] if group else [other.name])
            self.assertEqual(dict(self.employee.project_access.values_list('project', 'role')),
                             {'dashboards': ANALYST, self.project: ANALYST})

    def test_group_admin_loses_access_on_personal_override(self):
        self.grant.delete()
        group = Group.objects.create(name='SB managers')
        GroupProjectAccess.objects.create(group=group, project=self.project, role=ADMIN)
        self.actor.groups.add(group)
        self.assertEqual(self.client.get(self.tree).status_code, 200)
        self.assertEqual(self.client.post(self.tree, self.data).status_code, 302)
        UserProjectAccess.objects.create(user=self.actor, project=self.project, role=ANALYST)
        home = self.client.get(self.index)
        self.assertNotContains(home, self.tree)
        self.assertNotContains(home, 'Права доступа')
        self.assertEqual(self.client.get(self.tree).status_code, 403)
        self.assertEqual(self.client.post(self.tree, dict(self.data, sb_level='editors')).status_code, 403)
        self.assertEqual(list(self.employee.groups.values_list('name', flat=True)), ['sb_vrf_viewers'])

    @patch('base.user_views.invite')
    def test_user_management_and_other_projects_remain_forbidden(self, invite):
        for url in (self.users, self.users + '?project=motivation', self.tree + f'&edit={self.employee.pk}',
                    reverse('portal_user_groups') + '?project=split_monitoring'):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 403)
                self.assertEqual(self.client.post(url, self.data).status_code, 403)
        for data in (dict(action='invite', user=self.employee.pk, recipient=self.employee.email),
                     dict(user=self.employee.pk, username='modified', portal_role=ADMIN),
                     dict(self.data, motivation_role=ADMIN), dict(self.data, sb_level='owners')):
            with self.subTest(data=data):
                self.assertIn(self.client.post(self.tree, data).status_code, (400, 403))
        invite.assert_not_called()
        self.employee.refresh_from_db()
        self.assertEqual(self.employee.username, 'sb-employee')
        self.assertFalse(self.employee.project_access.exists())
        self.assertFalse(self.employee.groups.exists())

    def start_preview(self, target=None):
        self.admin = User.objects.create_superuser('preview-admin')
        self.client.force_login(self.admin)
        target = target or self.actor
        self.client.post(reverse('portal_user_preview'), {'user': target.pk, 'preview_project': self.project})
        return reverse('portal_preview_sb_permissions', args=[target.pk]) + '?project=split_monitoring'

    def test_preview_grant_change_and_revoke_are_scoped_and_audited_as_actual_admin(self):
        action = self.start_preview()
        home = self.client.get(self.index)
        self.assertContains(home, f'href="{self.tree}"')
        self.assertContains(home, 'Вы можете менять права в SB от своего имени.')
        self.assertContains(home, 'disabled aria-describedby="sb-preview-hint"', count=1)
        tree = self.client.get(self.tree)
        self.assertContains(tree, f'action="{action}"')
        self.assertNotContains(tree, 'id="user-editor"')
        self.assertNotContains(tree, self.employee.email)
        other = Group.objects.create(name='Unrelated')
        self.employee.groups.add(other)
        for level, group in [('viewers', 'sb_vrf_viewers'), ('editors', 'vrf_editors'), ('remove', None)]:
            data = dict(self.data, sb_level=level)
            if level == 'remove':
                data['previous'] = 'editors'
            response = self.client.post(action, data)
            self.assertRedirects(response, self.tree + '&section=vrf#sb-vrf')
            self.assertCountEqual(self.employee.groups.values_list('name', flat=True),
                                  [other.name, group] if group else [other.name])
        self.assertEqual(self.client.session[SESSION_KEY]['target'], str(self.actor.pk))
        entries = LogEntry.objects.filter(user=self.admin, object_id=str(self.employee.pk),
                                          action_flag=CHANGE).order_by('pk')
        self.assertEqual(len(entries), 3)
        for entry, change in zip(entries, ('Нет назначения → Чтение', 'Чтение → Изменение', 'Изменение → Доступ снят')):
            self.assertIn(f'VRF (vrf) · {change}', entry.change_message)
            self.assertIn(self.actor.username, entry.change_message)

    def test_preview_does_not_allow_other_admin_actions_or_unprotected_posts(self):
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.actor)
        self.assertEqual(strict.post(self.tree, self.data).status_code, 403)
        action = self.start_preview()
        strict.cookies = self.client.cookies
        self.assertEqual(strict.post(action, self.data).status_code, 403)
        self.assertEqual(self.client.post(self.tree, self.data).status_code, 403)
        self.assertEqual(self.client.post(self.users, {'action': 'invite'}).status_code, 403)
        self.assertEqual(self.client.get(self.users + '?project=motivation').status_code, 403)
        self.assertEqual(self.client.post(action + '&project=motivation', self.data).status_code, 403)
        self.assertEqual(self.client.post(action, dict(self.data, portal_role=ADMIN)).status_code, 403)
        self.assertEqual(self.client.post(action, dict(self.data, sb_level='owners')).status_code, 400)
        self.assertFalse(self.employee.project_access.exists())
        self.assertFalse(self.employee.groups.exists())
        self.assertFalse(LogEntry.objects.exists())

    def test_preview_action_requires_both_current_roles_and_the_same_viewed_user(self):
        action = self.start_preview()
        self.grant.role = ANALYST
        self.grant.save()
        self.assertNotContains(self.client.get(self.index), self.tree)
        self.assertEqual(self.client.get(self.tree).status_code, 403)
        self.assertEqual(self.client.post(action, self.data).status_code, 403)
        self.grant.role = ADMIN
        self.grant.save()
        second = User.objects.create_user('sb-second')
        UserProjectAccess.objects.create(user=second, project=self.project, role=ADMIN)
        self.client.post(reverse('portal_user_preview'), {'user': second.pk})
        self.assertEqual(self.client.post(action, self.data).status_code, 403)
        self.client.post(reverse('portal_stop_preview'))
        self.assertEqual(self.client.post(action, self.data).status_code, 403)
        self.client.post(reverse('portal_user_preview'), {'user': self.actor.pk})
        self.admin.is_superuser = False
        self.admin.save()
        self.assertEqual(self.client.post(action, self.data).status_code, 403)
        self.assertFalse(self.employee.project_access.exists())
        self.assertFalse(self.employee.groups.exists())

    def test_preview_even_of_da_admin_cannot_bypass_sb_delegation_limits(self):
        action = self.start_preview(User.objects.create_superuser('second-da-admin'))
        page = self.client.get(self.tree)
        self.assertContains(page, f'action="{action}"')
        self.assertNotContains(page, 'id="user-editor"')
        group = Group.objects.get(name='vrf_editors')
        with self.settings(SALES_PLANNING_BRANCH_GROUPS={group.name: ['Филиал А']}):
            self.client.post(action, dict(self.data, sb_level='editors'))
        self.client.post(action, dict(self.data, sb_account=self.actor.pk))
        self.assertFalse(self.employee.project_access.exists())
        self.assertFalse(self.employee.groups.exists())
        self.assertFalse(self.actor.groups.exists())
        self.assertFalse(LogEntry.objects.exists())

    def test_protected_targets_cannot_be_changed(self):
        admin = User.objects.create_superuser('da-admin')
        disabled = User.objects.create_user('disabled', is_active=False)
        denied = User.objects.create_user('denied')
        UserProjectAccess.objects.create(user=denied, project=self.project, role='')
        self.employee.groups.add(Group.objects.get(name='vrf_owners'))
        UserProjectAccess.objects.create(user=self.employee, project=self.project, role=ANALYST)
        for target in (admin, self.actor, disabled, denied, self.employee):
            with self.subTest(target=target.username):
                before = list(target.project_access.values_list('project', 'role'))
                memberships = list(target.groups.values_list('name', flat=True))
                response = self.client.post(self.tree, dict(self.data, sb_account=target.pk))
                self.assertIn(response.status_code, (302, 403))
                self.assertEqual(list(target.project_access.values_list('project', 'role')), before)
                self.assertCountEqual(target.groups.values_list('name', flat=True), memberships)

    def test_section_group_cannot_confer_an_unrelated_project(self):
        group = Group.objects.get(name='vrf_editors')
        GroupProjectAccess.objects.create(group=group, project='purchases', role=ADMIN)
        response = self.client.post(self.tree, dict(self.data, sb_level='editors'))
        self.assertIn(response.status_code, (302, 403))
        self.assertFalse(self.employee.project_access.exists())
        self.assertFalse(self.employee.groups.exists())

    def test_inherited_restrictions_and_dormant_permissions_are_preserved(self):
        forbidden = Group.objects.create(name='SB deny')
        GroupProjectAccess.objects.create(group=forbidden, project=self.project, role='')
        for group in (forbidden, Group.objects.get(name='rac_owners')):
            with self.subTest(group=group.name):
                self.employee.groups.set([group])
                self.client.post(self.tree, self.data)
                self.assertFalse(self.employee.project_access.exists())
                self.assertEqual(list(self.employee.groups.all()), [group])

    @override_settings(SALES_PLANNING_BRANCH_GROUPS={'sb_vrf_viewers': ['Филиал А']})
    def test_new_group_with_a_branch_mapping_cannot_be_created_by_delegation(self):
        self.assertFalse(Group.objects.filter(name='sb_vrf_viewers').exists())
        self.client.post(self.tree, self.data)
        self.assertFalse(self.employee.project_access.exists())
        self.assertFalse(self.employee.groups.exists())

    @override_settings(SALES_PLANNING_BRANCH_GROUPS={'vrf_editors': ['Филиал А']})
    def test_form_cannot_remove_a_group_that_also_grants_branch_access(self):
        group = Group.objects.get(name='vrf_editors')
        self.employee.groups.add(group)
        UserProjectAccess.objects.create(user=self.employee, project=self.project, role=ANALYST)
        self.client.post(self.tree, dict(self.data, sb_level='remove', previous='editors'))
        self.assertEqual(list(self.employee.groups.all()), [group])

    @override_settings(PLANNING_SB_APPS=[])
    def test_legacy_installation_does_not_expose_the_scoped_page(self):
        self.assertEqual(self.client.get(self.tree).status_code, 403)
        self.assertEqual(self.client.post(self.tree, self.data).status_code, 403)
        self.assertFalse(self.employee.project_access.exists())

    def test_new_sections_support_delegation_and_search_by_name(self):
        section = Section('supply_plan', 'План поставок', '', '/planning/supply/')
        self.employee.first_name = 'Алёна'
        self.employee.last_name = 'Соколова'
        self.employee.save()
        with patch('base.sb_registry.discovered', return_value={section.code: section}):
            self.assertContains(self.client.get(self.tree), 'id="sb-supply_plan"')
            self.client.post(self.tree, dict(self.data, sb_section=section.code))
            self.assertTrue(self.employee.groups.filter(name='sb_supply_plan_viewers').exists())
            match = self.client.get(self.users, {'q': 'СОКО алена', 'project': self.project})
            self.assertEqual(match.context['catalog'], [self.employee])
            self.assertEqual(self.client.get(self.tree + '&q=private').context['catalog'], [])
            self.client.post(self.tree, dict(self.data, sb_section=section.code, sb_level='remove', previous='viewers'))
            self.assertFalse(self.employee.groups.exists())
